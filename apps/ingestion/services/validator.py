import hashlib
from pathlib import Path

import pymupdf

from django.conf import settings
from django.core.exceptions import ValidationError


ALLOWED_EXTENSION = ".pdf"
PDF_SIGNATURE = b"%PDF-"


def calculate_file_hash(uploaded_file):
    """
    Calculate the SHA-256 hash of an uploaded file.
    """

    sha256 = hashlib.sha256()

    uploaded_file.seek(0)

    try:
        for chunk in uploaded_file.chunks():
            sha256.update(chunk)

        return sha256.hexdigest()

    finally:
        uploaded_file.seek(0)


def validate_pdf(uploaded_file, *, past_paper=False):
    """
    Validate PDF format, size, structure and page count.

    Return validated PDF metadata and SHA-256 hash.
    """

    try:

        # Check 1: Empty file
        if not uploaded_file or uploaded_file.size == 0:
            raise ValidationError(
                "The uploaded file is empty.",
                code="empty_file"
            )

        # Check 2: File extension
        extension = Path(
            uploaded_file.name
        ).suffix.lower()

        if extension != ALLOWED_EXTENSION:
            raise ValidationError(
                "Only PDF files are allowed.",
                code="invalid_extension"
            )

        # Check 3: File size
        max_size = settings.PAST_PAPER_MAX_SIZE_MB if past_paper else settings.PDF_MAX_SIZE_MB
        if uploaded_file.size > max_size * 1024 * 1024:
            raise ValidationError(
                f"PDF file size must not exceed {max_size} MB.",
                code="file_too_large"
            )

        # Check 4: PDF signature
        uploaded_file.seek(0)

        signature = uploaded_file.read(5)

        if signature != PDF_SIGNATURE:
            raise ValidationError(
                "The file does not have a valid PDF signature.",
                code="invalid_signature"
            )

        # Read PDF from the beginning
        uploaded_file.seek(0)

        pdf_data = uploaded_file.read()

        try:

            with pymupdf.open(
                stream=pdf_data,
                filetype="pdf"
            ) as document:

                # Check 5: Corrupted PDF
                if document.is_repaired:
                    raise ValidationError(
                        "The PDF is corrupted or malformed.",
                        code="malformed_pdf"
                    )

                # Check 6: Password protection
                if (
                    document.needs_pass
                    or document.is_encrypted
                ):
                    raise ValidationError(
                        "Password-protected PDFs are not allowed.",
                        code="password_protected"
                    )

                # Get physical page count
                page_count = document.page_count

                # Check 7: Empty PDF
                if page_count == 0:
                    raise ValidationError(
                        "The PDF contains no pages.",
                        code="no_pages"
                    )

                # Check 8: Maximum page count
                if page_count > settings.PDF_MAX_PAGES:
                    raise ValidationError(
                        f"Page limit exceeded (maximum {settings.PDF_MAX_PAGES}).",
                        code="too_many_pages"
                    )

                # Check that each physical page can be loaded
                for index in range(page_count):
                    document.load_page(index)

        except (
            pymupdf.FileDataError,
            RuntimeError,
            ValueError
        ) as error:

            raise ValidationError(
                "The PDF could not be opened or read.",
                code="corrupted_pdf"
            ) from error

        # Calculate SHA-256 after successful validation
        file_hash = calculate_file_hash(uploaded_file)

        # Return validated metadata
        return {
            "original_filename": uploaded_file.name,
            "file_size": uploaded_file.size,
            "page_count": page_count,
            "sha256": file_hash,
            "content_type": "application/pdf",
        }

    finally:

        if uploaded_file is not None:
            uploaded_file.seek(0)
