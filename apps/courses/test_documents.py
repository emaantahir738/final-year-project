import tempfile
from django.apps import apps
from django.contrib.auth import get_user_model

from pathlib import Path
from unittest.mock import patch


from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile

from django.db import IntegrityError
from django.test import TransactionTestCase
from django.urls import reverse

from apps.courses.models import Course, Document
from apps.courses.services.documents import upload_document

from apps.ingestion.models import ProcessingJob
from apps.ingestion.test_validator import create_pdf_bytes


User = get_user_model()


def create_test_user(identifier, role):

    user_fields = {
        User.USERNAME_FIELD: (
            f"{identifier}@example.com"
            if User.USERNAME_FIELD == "email"
            else identifier
        ),
    }

    if (
        User.USERNAME_FIELD != "email"
        and any(
            field.name == "email"
            for field in User._meta.fields
        )
    ):
        user_fields["email"] = (
            f"{identifier}@example.com"
        )

    user = User.objects.create_user(
        password="TestPassword123!",
        **user_fields,
    )

    # Identify the existing account profile model.

    profile_models = [
        model
        for model in apps.get_app_config(
            "accounts"
        ).get_models()
        if {"user", "role"}.issubset(
            {
                field.name
                for field in model._meta.fields
            }
        )
    ]

    if len(profile_models) != 1:

        raise RuntimeError(
            "Could not identify a unique account "
            "profile model with user and role fields."
        )

    Profile = profile_models[0]

    # Resolve the actual role value.

    role_field = Profile._meta.get_field("role")

    role_value = next(
        (
            value
            for value, label in role_field.flatchoices
            if str(value).lower() == role.lower()
            or str(label).lower() == role.lower()
        ),
        None,
    )

    if role_value is None:

        raise ValueError(
            f"Unsupported account role: {role}"
        )

    # Create or update the user's profile.

    Profile.objects.update_or_create(
        user=user,
        defaults={
            "role": role_value,
        },
    )

    return user


class DocumentUploadTests(TransactionTestCase):

    def setUp(self):

        self.teacher = create_test_user(
            "pdfteacher",
            "teacher",
        )

        self.other_teacher = create_test_user(
            "otherpdfteacher",
            "teacher",
        )

        self.student = create_test_user(
            "pdfstudent",
            "student",
        )

        self.course = Course.objects.create(
            code="TEST-PDF",
            title="PDF Testing Course",
            created_by=self.teacher,
        )

        self.other_course = Course.objects.create(
            code="TEST-OTHER",
            title="Other Course",
            created_by=self.other_teacher,
        )

        # Isolate test files from actual uploaded handouts.

        self.temp_directory = tempfile.TemporaryDirectory()

        self.addCleanup(
            self.temp_directory.cleanup
        )

        storage = FileSystemStorage(
            location=self.temp_directory.name
        )

        file_field = Document._meta.get_field(
            "file"
        )

        storage_patch = patch.object(
            file_field,
            "storage",
            storage,
        )

        storage_patch.start()

        self.addCleanup(storage_patch.stop)

        self.pdf_data = create_pdf_bytes()

        self.client.force_login(self.teacher)

    def make_upload(self, filename="sample.pdf"):

        return SimpleUploadedFile(
            filename,
            self.pdf_data,
            content_type="application/pdf",
        )

    def create_document(self):

        return upload_document(
            course=self.course,
            uploaded_file=self.make_upload(),
            user=self.teacher,
        )

    def upload_url(self):

        return reverse(
            "courses:document_upload",
            args=[self.course.pk],
        )

    def test_valid_pdf_upload(self):

        response = self.client.post(
            self.upload_url(),
            {"file": self.make_upload()},
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.assertEqual(
            Document.objects.count(),
            1,
        )

    def test_document_metadata_is_saved(self):

        document = self.create_document()

        self.assertEqual(
            document.course,
            self.course,
        )

        self.assertEqual(
            document.uploaded_by,
            self.teacher,
        )

        self.assertEqual(
            document.total_pages,
            1,
        )

        self.assertEqual(
            document.file_size,
            len(self.pdf_data),
        )

        self.assertEqual(
            document.status,
            Document.Status.UPLOADED,
        )

    def test_original_pdf_is_preserved(self):

        document = self.create_document()

        with document.file.open("rb") as pdf_file:

            stored_data = pdf_file.read()

        self.assertEqual(
            stored_data,
            self.pdf_data,
        )

    def test_processing_job_is_created(self):

        document = self.create_document()

        job = ProcessingJob.objects.get(
            document=document,
        )

        self.assertEqual(
            job.status,
            ProcessingJob.Status.PENDING,
        )

        self.assertEqual(
            job.current_stage,
            ProcessingJob.Stage.QUEUED,
        )

        self.assertEqual(job.progress, 0)

    def test_duplicate_pdf_is_rejected(self):

        self.create_document()

        response = self.client.post(
            self.upload_url(),
            {
                "file": self.make_upload(
                    "different-name.pdf"
                )
            },
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertContains(
            response,
            "already been uploaded",
        )

        self.assertEqual(
            Document.objects.count(),
            1,
        )

        self.assertEqual(
            ProcessingJob.objects.count(),
            1,
        )

    def test_same_pdf_allowed_in_different_courses(self):

        self.create_document()

        upload_document(
            course=self.other_course,
            uploaded_file=self.make_upload(),
            user=self.other_teacher,
        )

        self.assertEqual(
            Document.objects.count(),
            2,
        )

    def test_invalid_pdf_creates_no_records(self):

        invalid_file = SimpleUploadedFile(
            "fake.pdf",
            b"Invalid content",
            content_type="application/pdf",
        )

        response = self.client.post(
            self.upload_url(),
            {"file": invalid_file},
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            Document.objects.count(),
            0,
        )

        self.assertEqual(
            ProcessingJob.objects.count(),
            0,
        )

        self.assertEqual(
            list(
                Path(self.temp_directory.name)
                .rglob("*.pdf")
            ),
            [],
        )

    def test_student_cannot_upload_pdf(self):

        self.client.force_login(self.student)

        response = self.client.post(
            self.upload_url(),
            {"file": self.make_upload()},
        )

        self.assertEqual(
            response.status_code,
            403,
        )

        self.assertEqual(
            Document.objects.count(),
            0,
        )

    def test_other_teacher_cannot_upload_pdf(self):

        self.client.force_login(
            self.other_teacher
        )

        response = self.client.post(
            self.upload_url(),
            {"file": self.make_upload()},
        )

        self.assertEqual(
            response.status_code,
            404,
        )

    def test_archived_course_rejects_upload(self):

        self.course.is_active = False

        self.course.save()

        response = self.client.post(
            self.upload_url(),
            {"file": self.make_upload()},
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_owner_can_download_document(self):

        document = self.create_document()

        response = self.client.get(
            reverse(
                "courses:document_download",
                args=[
                    self.course.pk,
                    document.pk,
                ],
            )
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response["Content-Type"],
            "application/pdf",
        )

        try:

            downloaded_data = b"".join(
                response.streaming_content
            )

            self.assertEqual(
                downloaded_data,
                self.pdf_data,
            )

        finally:

            response.close()

    def test_other_teacher_cannot_download_document(self):

        document = self.create_document()

        self.client.force_login(
            self.other_teacher
        )

        response = self.client.get(
            reverse(
                "courses:document_download",
                args=[
                    self.course.pk,
                    document.pk,
                ],
            )
        )

        self.assertEqual(
            response.status_code,
            404,
        )

    def test_student_cannot_download_document(self):

        document = self.create_document()

        self.client.force_login(self.student)

        response = self.client.get(
            reverse(
                "courses:document_download",
                args=[
                    self.course.pk,
                    document.pk,
                ],
            )
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_unauthenticated_download_is_rejected(self):

        document = self.create_document()

        self.client.logout()

        response = self.client.get(
            reverse(
                "courses:document_download",
                args=[
                    self.course.pk,
                    document.pk,
                ],
            )
        )

        self.assertEqual(
            response.status_code,
            302,
        )

    def test_document_cannot_be_accessed_using_wrong_course(self):

        document = self.create_document()

        second_course = Course.objects.create(
            code="TEST-SECOND",
            title="Second Course",
            created_by=self.teacher,
        )

        response = self.client.get(
            reverse(
                "courses:document_download",
                args=[
                    second_course.pk,
                    document.pk,
                ],
            )
        )

        self.assertEqual(
            response.status_code,
            404,
        )

    def test_database_failure_cleans_up_uploaded_file(self):

        with patch(
            "apps.courses.services.documents."
            "ProcessingJob.objects.create",
            side_effect=IntegrityError(
                "Simulated database failure"
            ),
        ):

            with self.assertRaises(IntegrityError):

                self.create_document()

        self.assertEqual(
            Document.objects.count(),
            0,
        )

        self.assertEqual(
            ProcessingJob.objects.count(),
            0,
        )

        remaining_files = list(
            Path(self.temp_directory.name)
            .rglob("*.pdf")
        )

        self.assertEqual(
            remaining_files,
            [],
        )