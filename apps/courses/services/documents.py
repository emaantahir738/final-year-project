import logging

from django.core.exceptions import (
    PermissionDenied,
    ValidationError,
)

from django.db import (
    IntegrityError,
    transaction,
)

from apps.courses.models import (
    Course,
    Document,
)

from apps.courses.permissions import managed_courses

from apps.ingestion.models import ProcessingJob

from apps.ingestion.services.validator import validate_pdf


logger = logging.getLogger(__name__)


def upload_document(
    *,
    course,
    uploaded_file,
    user,
):

    # Enforce course ownership and teacher permissions.

    if not managed_courses(user).filter(
        pk=course.pk,
        is_active=True,
    ).exists():

        raise PermissionDenied(
            "You cannot upload documents to this course."
        )

    # Validate the original PDF.

    metadata = validate_pdf(uploaded_file)

    # Reject duplicate files within the same course.

    if Document.objects.filter(
        course=course,
        file_hash=metadata.file_hash,
    ).exists():

        raise ValidationError(
            "This PDF has already been uploaded "
            "to this course."
        )

    document = Document(
        course=course,
        uploaded_by=user,
        document_type=Document.DocumentType.HANDOUT,
        original_filename=metadata.original_filename,
        file_hash=metadata.file_hash,
        file_size=metadata.file_size,
        total_pages=metadata.total_pages,
        status=Document.Status.UPLOADED,
    )

    saved_file_name = None

    storage = document.file.storage

    try:

        # File storage is not transactional.
        # Track the stored filename for failure cleanup.

        with transaction.atomic(durable=True):

            # Recheck course authorization.

            current_course = Course.objects.filter(
                pk=course.pk,
                is_active=True,
            ).first()

            if (
                current_course is None
                or not managed_courses(user).filter(
                    pk=course.pk
                ).exists()
            ):

                raise PermissionDenied(
                    "This course is unavailable."
                )

            # Save the original PDF without modification.

            uploaded_file.seek(0)

            document.file.save(
                metadata.original_filename,
                uploaded_file,
                save=False,
            )

            saved_file_name = document.file.name

            # Validate and save document metadata.

            document.full_clean()

            document.save(force_insert=True)

            # Register the processing job.

            ProcessingJob.objects.create(
                document=document,
                status=ProcessingJob.Status.PENDING,
                current_stage=ProcessingJob.Stage.QUEUED,
                progress=0,
                attempts=0,
            )

    except Exception as error:

        # Remove the stored file if database operations fail.

        if saved_file_name:

            try:

                storage.delete(saved_file_name)

            except Exception:

                logger.exception(
                    "Failed to clean up uploaded PDF: %s",
                    saved_file_name,
                )

        if isinstance(error, IntegrityError):

            if Document.objects.filter(
                course=course,
                file_hash=metadata.file_hash,
            ).exists():

                raise ValidationError(
                    "This PDF has already been uploaded "
                    "to this course."
                ) from error

        raise

    return document