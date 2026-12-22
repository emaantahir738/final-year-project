import logging

from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.utils import timezone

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

            lecture = Lecture.objects.select_for_update().filter(
                course=course,
                number=lecture_number
            ).first()

            # Create missing lecture

            if lecture is None:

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
