import logging

from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.utils import timezone
from .lecture_matching import LectureMatcher

from apps.courses.models import (
    Lecture,
    Document,
    LecturePresentation,
    PresentationSlide,
)
from apps.courses.permissions import managed_courses


logger = logging.getLogger(__name__)


def save_pptx_presentation(
    *,
    course,
    uploaded_by,
    uploaded_file,
    lecture_number,
    confirm_create_lecture,
    lecture_title,
    validation_result,
):

    stored_file_name = None
    storage = None

    try:

        with transaction.atomic():

            # Check active course

            course = managed_courses(uploaded_by).select_for_update().filter(
                pk=course.pk,
                is_active=True
            ).first()

            if course is None:

                raise ValidationError(
                    "This course is no longer active."
                )

            file_hash = validation_result["file_hash"]
            # The course lock serializes repeat submissions. Each lecture owns
            # its review state, while identical files share private storage.
            matches = course.documents.filter(
                document_type=Document.DocumentType.PPTX, file_hash=file_hash,
            )
            decks = LecturePresentation.objects.select_related("lecture").filter(
                document__in=matches, lecture__course=course,
            )
            if lecture_number is not None:
                decks = decks.filter(lecture__number=lecture_number)
            existing = decks.order_by("-pk").first()
            if existing:
                document = matches.select_for_update().get(pk=existing.document_id)
                existing.document = document
                if document.status == Document.Status.ARCHIVED:
                    document.status = document.status_before_archive or Document.Status.UPLOADED
                    document.status_before_archive = ""
                    document.save(update_fields=["status", "status_before_archive"])
                return existing, False

            # Check whether lecture exists

            if lecture_number is None:
                lectures = list(course.lectures.prefetch_related("topics"))
                if not lectures:
                    raise ValidationError("Enter a lecture number to create the first lecture.")
                slides = validation_result["slides"]
                lecture, uncertain = LectureMatcher(lectures).match(
                    slides[0]["text"][:255], " ".join(s["text"] for s in slides),
                )
                if uncertain:
                    raise ValidationError("Enter the lecture number to confirm where these slides belong.")
            else:
                lecture = course.lectures.select_for_update().filter(number=lecture_number).first()

            # Create missing lecture

            if lecture is None:
                if course.lectures.exists():
                    raise ValidationError("Select an existing lecture number from this course.")

                if not confirm_create_lecture:

                    raise ValidationError(
                        "Teacher confirmation is required "
                        "to create a new lecture."
                    )

                if not lecture_title.strip():

                    raise ValidationError(
                        "Lecture title is required."
                    )

                lecture = Lecture(

                    course=course,

                    number=lecture_number,

                    title=lecture_title.strip(),

                    description="",

                    discovery_source=(
                        Lecture.DiscoverySource.MANUAL
                    ),

                    is_verified=True

                )

                lecture.full_clean()

                lecture.save()

            # Deleting a lecture cascades to its slides, but keeps the private
            # document and its history. A new attachment needs a fresh review.
            document = matches.select_for_update().exclude(
                pk__in=LecturePresentation.objects.values("document_id"),
            ).exclude(status=Document.Status.PROCESSING).exclude(
                processing_jobs__status__in=["pending", "running"],
            ).first()
            if document is None:
                shared_path = matches.select_for_update().values_list("file", flat=True).first()
                document = Document(
                    file=shared_path or "",
                    course=course, uploaded_by=uploaded_by, document_type=Document.DocumentType.PPTX,
                    original_filename=uploaded_file.name, file_hash=file_hash,
                    file_size=validation_result["file_size"],
                )
            document.title = f"Lecture {lecture.number} - {lecture.title}"[:255]
            document.total_pages = validation_result["total_slides"]
            document.status = Document.Status.NEEDS_REVIEW
            document.status_before_archive = ""
            document.processing_version = "pptx-v1"
            document.processed_at = timezone.now()
            document.approved_at = None
            document.approved_by = None
            document.error_message = ""

            if not document.file or not document.file.storage.exists(document.file.name):
                uploaded_file.seek(0)
                storage = document.file.storage
                document.file.save(uploaded_file.name, uploaded_file, save=False)
                stored_file_name = document.file.name

            document.full_clean()
            document.save()
            presentation = LecturePresentation(
                lecture=lecture, document=document, total_slides=document.total_pages,
            )
            presentation.full_clean()
            presentation.save()
            PresentationSlide.objects.bulk_create([
                PresentationSlide(
                    presentation=presentation, slide_number=slide["slide_number"], extracted_text=slide["text"],
                )
                for slide in validation_result["slides"]
            ])

        return presentation, True

    except Exception as error:

        # Remove stored file if database saving fails

        if storage is not None and stored_file_name:

            try:

                storage.delete(stored_file_name)

            except Exception:

                logger.exception(
                    "Failed to clean up uploaded PPTX file."
                )

        if isinstance(error, IntegrityError):

            raise ValidationError(
                "The course changed while saving the presentation. Refresh the page and try again."
            ) from error

        raise

    finally:

        uploaded_file.seek(0)
