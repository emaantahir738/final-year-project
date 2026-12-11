import hashlib

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from django.conf import settings
from django.core.exceptions import ValidationError


@dataclass(frozen=True)
class PDFMetadata:

    original_filename: str
    file_hash: str
    file_size: int
    total_pages: int


def validate_pdf(uploaded_file):

    # Read configured limits.

    max_size_mb = settings.PDF_MAX_SIZE_MB
    max_size_bytes = max_size_mb * 1024 * 1024
    max_pages = settings.PDF_MAX_PAGES

    # Validate file existence.

    if uploaded_file is None:

        raise ValidationError(
            "Please select a PDF file."
        )

    # Validate file extension.

    filename = Path(uploaded_file.name).name

    if Path(filename).suffix.lower() != ".pdf":

        raise ValidationError(
            "Only PDF files are allowed."
        )

    # Reject empty files.

    if uploaded_file.size <= 0:

        raise ValidationError(
            "The uploaded file is empty."
        )

    # Validate the file size.

    if uploaded_file.size > max_size_bytes:

        raise ValidationError(
            f"PDF size must not exceed "
            f"{max_size_mb} MB."
        )

    try:

        # Read the original PDF bytes.

        uploaded_file.seek(0)

        file_data = uploaded_file.read(
            max_size_bytes + 1
        )

        if not file_data:

            raise ValidationError(
                "The uploaded file is empty."
            )

        if len(file_data) > max_size_bytes:

            raise ValidationError(
                f"PDF size must not exceed "
                f"{max_size_mb} MB."
            )

        # Validate the PDF signature.

        if not file_data.startswith(b"%PDF-"):

            raise ValidationError(
                "The uploaded file is not a valid PDF."
            )

        # Calculate SHA-256 fingerprint.

        file_hash = hashlib.sha256(
            file_data
        ).hexdigest()

        # Open and inspect the PDF.

        with pymupdf.open(
            stream=file_data,
            filetype="pdf",
        ) as pdf:

            if not pdf.is_pdf:

                raise ValidationError(
                    "Invalid PDF document."
                )

            # Reject password-protected PDFs.

            if pdf.needs_pass or pdf.is_encrypted:

                raise ValidationError(
                    "Password-protected PDFs "
                    "are not supported."
                )

            # Reject other encrypted PDFs.

            encryption_type, _ = pdf.xref_get_key(
                -1,
                "Encrypt",
            )

            if encryption_type != "null":

                raise ValidationError(
                    "Encrypted PDFs are not supported."
                )

            # Reject PDFs requiring structural repair.

            if pdf.is_repaired:

                raise ValidationError(
                    "The PDF is damaged or malformed."
                )

            total_pages = pdf.page_count

            # Validate physical page count.

            if total_pages <= 0:

                raise ValidationError(
                    "The PDF contains no pages."
                )

            if total_pages > max_pages:

                raise ValidationError(
                    f"PDF must not contain more "
                    f"than {max_pages} pages."
                )

            # Verify that physical pages can be opened.
            # Do not extract text in this PR.

            for page_index in range(total_pages):

                pdf.load_page(page_index)

            if pdf.is_repaired:

                raise ValidationError(
                    "The PDF contains structural damage."
                )

        return PDFMetadata(
            original_filename=filename,
            file_hash=file_hash,
            file_size=len(file_data),
            total_pages=total_pages,
        )

    except ValidationError:

        raise

    except (RuntimeError, ValueError, OSError) as error:

        raise ValidationError(
            "The PDF could not be opened. "
            "It may be corrupted or malformed."
        ) from error

    finally:

        # Reset the uploaded file before storage.

        uploaded_file.seek(0)