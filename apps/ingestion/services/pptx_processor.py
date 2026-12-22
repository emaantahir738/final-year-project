import logging

from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.utils import timezone
<<<<<<< HEAD

from apps.courses.models import (
=======
from .lecture_matching import LectureMatcher

from apps.courses.models import (
    Course,
>>>>>>> agents/1-add-back-button-on-almost-every-screen
    Lecture,
    Document,
    LecturePresentation,
    PresentationSlide,
)
<<<<<<< HEAD
from apps.courses.permissions import managed_courses
=======
>>>>>>> agents/1-add-back-button-on-almost-every-screen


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

<<<<<<< HEAD
            course = managed_courses(uploaded_by).select_for_update().filter(
=======
            course = Course.objects.select_for_update().filter(
>>>>>>> agents/1-add-back-button-on-almost-every-screen
                pk=course.pk,
                is_active=True
            ).first()

            if course is None:

                raise ValidationError(
                    "This course is no longer active."
                )

            # Check duplicate again before saving

            file_hash = validation_result["file_hash"]

            if Document.objects.filter(
                course=course,
                file_hash=file_hash
            ).exists():

                raise ValidationError(
                    "This presentation already exists "
                    "in the selected course."
                )

            # Check whether lecture exists

<<<<<<< HEAD
            lecture = Lecture.objects.select_for_update().filter(
                course=course,
                number=lecture_number
            ).first()
=======
            if lecture_number is None:
                lectures = list(course.lectures.prefetch_related("topics"))
                if not lectures:
                    raise ValidationError("Enter a lecture number to create the first lecture.")
                slides = validation_result["slides"]
                lecture, _ = LectureMatcher(lectures).match(
                    slides[0]["text"][:255], " ".join(s["text"] for s in slides),
                )
            else:
                lecture = course.lectures.filter(number=lecture_number).first()
>>>>>>> agents/1-add-back-button-on-almost-every-screen

            # Create missing lecture

            if lecture is None:
<<<<<<< HEAD
=======
                if course.lectures.exists():
                    raise ValidationError("Select an existing lecture number from this course.")
>>>>>>> agents/1-add-back-button-on-almost-every-screen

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

            # Prepare the document record

            document = Document(

                course=course,

                uploaded_by=uploaded_by,

                document_type=Document.DocumentType.PPTX,

                title=(
                    f"Lecture {lecture.number} - "
                    f"{lecture.title}"
                )[:255],

                original_filename=uploaded_file.name,

                file=uploaded_file,

                file_hash=file_hash,

                file_size=validation_result["file_size"],

                total_pages=validation_result["total_slides"],

                status=Document.Status.NEEDS_REVIEW,

                processing_version="pptx-v1",

                processed_at=timezone.now()

            )

            document.full_clean()

            # Save original PowerPoint privately

            uploaded_file.seek(0)

            storage = document.file.storage

            document.file.save(
                uploaded_file.name,
                uploaded_file,
                save=False
            )

            stored_file_name = document.file.name

            document.save(force_insert=True)

            # Create presentation record

            presentation = LecturePresentation(

                lecture=lecture,

                document=document,

                total_slides=validation_result[
                    "total_slides"
                ]

            )

            presentation.full_clean()

            presentation.save()

            # Prepare individual slide records

            slide_records = []

            for slide in validation_result["slides"]:

                slide_records.append(

                    PresentationSlide(

                        presentation=presentation,

                        slide_number=slide[
                            "slide_number"
                        ],

                        extracted_text=slide[
                            "text"
                        ]

                    )

                )

            # Save all extracted slides

            PresentationSlide.objects.bulk_create(
                slide_records
            )

        return presentation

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
                "The presentation could not be saved "
                "because of a duplicate or database conflict."
            ) from error

        raise

    finally:

        uploaded_file.seek(0)
