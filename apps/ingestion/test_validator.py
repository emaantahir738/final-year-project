import hashlib

import pymupdf

from django.core.exceptions import ValidationError

from django.core.files.uploadedfile import SimpleUploadedFile

from django.test import SimpleTestCase, override_settings

from apps.ingestion.services.validator import validate_pdf

def create_pdf_bytes(page_count=1):

    with pymupdf.open() as pdf:

        for number in range(page_count):

            page = pdf.new_page()

            page.insert_text(
                (72, 72),
                f"Test Page {number + 1}",
            )

        return pdf.tobytes()

def create_uploaded_pdf(
    filename="sample.pdf",
    page_count=1,
):

    return SimpleUploadedFile(
        filename,
        create_pdf_bytes(page_count),
        content_type="application/pdf",
    )

class PDFValidatorTests(SimpleTestCase):

    def test_valid_pdf_is_accepted(self):

        uploaded_file = create_uploaded_pdf()

        metadata = validate_pdf(uploaded_file)

        self.assertEqual(
            metadata.original_filename,
            "sample.pdf",
        )

        self.assertEqual(
            metadata.total_pages,
            1,
        )

        self.assertEqual(
            len(metadata.file_hash),
            64,
        )

    def test_sha256_hash_is_correct(self):

        pdf_data = create_pdf_bytes()

        uploaded_file = SimpleUploadedFile(
            "sample.pdf",
            pdf_data,
            content_type="application/pdf",
        )

        metadata = validate_pdf(uploaded_file)

        expected_hash = hashlib.sha256(
            pdf_data
        ).hexdigest()

        self.assertEqual(
            metadata.file_hash,
            expected_hash,
        )

    def test_invalid_extension_is_rejected(self):

        uploaded_file = create_uploaded_pdf(
            filename="sample.txt",
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    def test_uppercase_pdf_extension_is_accepted(self):

        uploaded_file = create_uploaded_pdf(
            filename="sample.PDF",
        )

        metadata = validate_pdf(uploaded_file)

        self.assertEqual(
            metadata.total_pages,
            1,
        )

    def test_empty_file_is_rejected(self):

        uploaded_file = SimpleUploadedFile(
            "empty.pdf",
            b"",
            content_type="application/pdf",
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    def test_fake_pdf_is_rejected(self):

        uploaded_file = SimpleUploadedFile(
            "fake.pdf",
            b"This is not a PDF.",
            content_type="application/pdf",
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    def test_corrupted_pdf_is_rejected(self):

        uploaded_file = SimpleUploadedFile(
            "corrupted.pdf",
            b"%PDF-1.7\nInvalid PDF content",
            content_type="application/pdf",
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    @override_settings(PDF_MAX_SIZE_MB=1)
    def test_oversized_pdf_is_rejected(self):

        uploaded_file = SimpleUploadedFile(
            "large.pdf",
            b"%PDF-1.7\n" + b"x" * (1024 * 1024),
            content_type="application/pdf",
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    @override_settings(PDF_MAX_PAGES=2)
    def test_page_limit_is_enforced(self):

        uploaded_file = create_uploaded_pdf(
            page_count=3,
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    def test_password_protected_pdf_is_rejected(self):

        with pymupdf.open() as pdf:

            pdf.new_page()

            encrypted_data = pdf.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                owner_pw="OwnerPassword123",
                user_pw="UserPassword123",
            )

        uploaded_file = SimpleUploadedFile(
            "protected.pdf",
            encrypted_data,
            content_type="application/pdf",
        )

        with self.assertRaises(ValidationError):

            validate_pdf(uploaded_file)

    def test_file_pointer_is_reset(self):

        uploaded_file = create_uploaded_pdf()

        validate_pdf(uploaded_file)

        self.assertEqual(
            uploaded_file.tell(),
            0,
        )

    def test_multiple_pages_are_counted_correctly(self):

        uploaded_file = create_uploaded_pdf(
            page_count=5,
        )

        metadata = validate_pdf(uploaded_file)

        self.assertEqual(
            metadata.total_pages,
            5,
        )