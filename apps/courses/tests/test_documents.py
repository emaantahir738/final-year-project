import tempfile
from pathlib import Path
from unittest.mock import patch

import fitz
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.courses.models import Course, Document, Lecture, PageSegment, Topic
from apps.courses.services import (
    approve_document,
    exclude_segment,
    eligible_segments,
    restore_segment,
    save_segment_review,
    upload_document,
    verify_segment,
)
from apps.ingestion.models import Job
from apps.ingestion.services.jobs import enqueue_handout_extraction
from apps.ingestion.services.jobs import claim_next_job, process_job


def make_pdf(text="Lecture 1: Data Structures\nStack\nA stack follows last-in first-out order."):
    pdf = fitz.open()
    page = pdf.new_page()
    if text:
        page.insert_text((50, 50), text)
    content = pdf.tobytes()
    pdf.close()
    return content


def make_multisection_pdf():
    pdf = fitz.open()
    pdf.new_page()
    page = pdf.new_page()
    page.insert_text(
        (50, 50),
        "Lecture 1: Data Structures\nStack follows LIFO.\n"
        "Lecture 9: Unknown Lecture\nThis section has no catalogue mapping.",
    )
    content = pdf.tobytes()
    pdf.close()
    return content


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DocumentTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.override = override_settings(
            DATA_DIR=Path(self.temp.name),
            PRIVATE_DOCUMENT_ROOT=Path(self.temp.name) / "uploads",
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        user = get_user_model().objects.create_user(username="teacher", password="SafePass123!")
        self.teacher = user
        UserProfile.objects.create(user=user, role=UserProfile.Role.TEACHER)
        self.course = Course.objects.create(code="DEMO101", title="Demo course", active=True)
        self.lecture = Lecture.objects.create(course=self.course, number=1, title="Data Structures")
        self.topic = Topic.objects.create(
            lecture=self.lecture, name="Stack", slug="stack", keywords=["LIFO", "push", "pop"]
        )

    def upload(self, content=None, name="handout.pdf", kind=Document.Kind.HANDOUT):
        file = SimpleUploadedFile(name, content or make_pdf(), content_type="application/pdf")
        return upload_document(file, self.course, kind, self.teacher)

    def test_upload_is_private_and_duplicate_content_is_rejected(self):
        content = make_pdf()
        document = self.upload(content)
        storage_path = Path(document.file.storage.path(document.file.name)).resolve()
        self.assertTrue(storage_path.is_relative_to(Path(self.temp.name).resolve()))
        with self.assertRaises(ValueError):
            document.file.url
        with self.assertRaisesMessage(Exception, "identical document"):
            self.upload(content, name="renamed-copy.pdf")
        self.assertEqual(Document.objects.count(), 1)

    def test_invalid_pdf_and_extension_are_rejected(self):
        with self.assertRaises(Exception):
            self.upload(b"not a pdf")
        with self.assertRaises(Exception):
            self.upload(make_pdf(), name="handout.txt")
        self.assertEqual(Document.objects.count(), 0)
        self.assertEqual(list((Path(self.temp.name) / "tmp").glob("*")), [])

    def test_encrypted_pdf_and_page_limit_are_rejected(self):
        encrypted = fitz.open()
        encrypted.new_page()
        encrypted_bytes = encrypted.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="password"
        )
        encrypted.close()
        with self.assertRaisesMessage(ValidationError, "Password-protected"):
            self.upload(encrypted_bytes)

        two_pages = fitz.open()
        two_pages.new_page()
        two_pages.new_page()
        two_page_bytes = two_pages.tobytes()
        two_pages.close()
        with override_settings(MAX_PDF_PAGES=1):
            with self.assertRaisesMessage(ValidationError, "1-page limit"):
                self.upload(two_page_bytes)

    def test_upload_size_limit_and_database_failure_cleanup(self):
        with override_settings(MAX_UPLOAD_MB=1):
            with self.assertRaisesMessage(ValidationError, "1 MB"):
                self.upload(b"x" * (1024 * 1024 + 1))
        with patch("apps.courses.services.Document.objects.create", side_effect=IntegrityError):
            with self.assertRaises(ValidationError):
                self.upload()
        self.assertEqual(list((Path(self.temp.name) / "uploads").rglob("*.pdf")), [])
        self.assertEqual(list((Path(self.temp.name) / "tmp").glob("*")), [])

    def test_worker_extracts_pages_and_moves_document_to_review(self):
        document = self.upload()
        job = enqueue_handout_extraction(self.teacher, document.pk)
        self.assertEqual(document.status, Document.Status.UPLOADED)
        self.assertEqual(Job.objects.get(pk=job.pk).status, Job.Status.QUEUED)
        claimed = claim_next_job()
        self.assertEqual(claimed.pk, job.pk)
        process_job(claimed)
        document.refresh_from_db()
        job.refresh_from_db()
        segment = document.segments.get()
        self.assertEqual(document.status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(job.status, Job.Status.SUCCEEDED)
        self.assertEqual(segment.page_number, 1)
        self.assertIn("last-in first-out", segment.text)
        self.assertIn("\n", segment.text)
        self.assertEqual(segment.lecture_id, self.lecture.pk)
        self.assertEqual(segment.topic_id, self.topic.pk)

    def test_blank_unmapped_and_multiple_lecture_sections_are_preserved(self):
        document = self.upload(make_multisection_pdf())
        job = enqueue_handout_extraction(self.teacher, document.pk)
        process_job(claim_next_job())
        document.refresh_from_db()
        segments = list(document.segments.order_by("page_number", "segment_number"))
        self.assertEqual(document.page_count, 2)
        self.assertEqual(len(segments), 3)
        self.assertEqual(segments[0].page_number, 1)
        self.assertEqual(segments[0].text, "")
        self.assertTrue(segments[0].warnings)
        self.assertEqual(segments[1].lecture_id, self.lecture.pk)
        self.assertIsNone(segments[2].lecture_id)
        self.assertTrue(any("not present" in warning for warning in segments[2].warnings))

    def test_past_paper_remains_unprocessed(self):
        document = self.upload(make_pdf(), name="exam.pdf", kind=Document.Kind.PAST_PAPER)
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("courses:document_extract", args=(document.pk,)))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Job.objects.count(), 0)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.UPLOADED)

    def test_teacher_upload_view_creates_document_and_redirects(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("courses:document_upload"),
            {
                "course": self.course.pk,
                "kind": Document.Kind.HANDOUT,
                "file": SimpleUploadedFile("teacher-upload.pdf", make_pdf()),
            },
        )
        document = Document.objects.get()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("courses:document_detail", args=(document.pk,)))
        self.assertEqual(document.status, Document.Status.UPLOADED)

    def test_retirement_retains_file_and_prevents_extraction(self):
        document = self.upload()
        stored_path = Path(document.file.storage.path(document.file.name))
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("courses:document_retire", args=(document.pk,)))
        self.assertEqual(response.status_code, 302)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.RETIRED)
        self.assertTrue(stored_path.is_file())
        self.client.post(reverse("courses:document_extract", args=(document.pk,)))
        self.assertEqual(Job.objects.count(), 0)

    def test_duplicate_page_segments_are_rejected_by_database_constraint(self):
        document = self.upload()
        PageSegment.objects.create(
            document=document, page_number=1, segment_number=1, text="Source text"
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PageSegment.objects.create(
                    document=document, page_number=1, segment_number=1, text="Duplicate segment"
                )

    def test_student_source_access_requires_ready_verified_content_and_escapes_text(self):
        student = get_user_model().objects.create_user(username="student", password="SafePass123!")
        UserProfile.objects.create(user=student, role=UserProfile.Role.STUDENT)
        document = self.upload()
        segment = PageSegment.objects.create(
            document=document,
            page_number=1,
            segment_number=1,
            text="<script>alert('x')</script>",
            lecture=self.lecture,
            topic=self.topic,
        )
        self.client.force_login(student)
        url = reverse("courses:source_page", args=(document.pk, 1))
        self.assertEqual(self.client.get(url).status_code, 404)
        document.status = Document.Status.READY
        document.save(update_fields=("status",))
        segment.verified_by = self.teacher
        from django.utils import timezone
        segment.verified_at = timezone.now()
        segment.save(update_fields=("verified_by", "verified_at"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>alert")
        segment.excluded = True
        segment.exclusion_reason = "Do not show."
        segment.verified_by = None
        segment.verified_at = None
        segment.save(update_fields=("excluded", "exclusion_reason", "verified_by", "verified_at"))
        self.assertEqual(self.client.get(url).status_code, 404)
        segment.excluded = False
        segment.exclusion_reason = ""
        segment.save(update_fields=("excluded", "exclusion_reason"))
        self.course.active = False
        self.course.save(update_fields=("active",))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_admin_document_detail_does_not_expose_a_file_url(self):
        admin = get_user_model().objects.create_superuser(
            username="admin", email="admin@example.com", password="SafePass123!"
        )
        document = self.upload()
        self.client.force_login(admin)
        response = self.client.get(reverse("admin:courses_document_change", args=(document.pk,)))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, str(Path(self.temp.name).resolve()))

    def test_cross_course_mapping_is_rejected(self):
        other = Course.objects.create(code="OTHER1", title="Other")
        other_lecture = Lecture.objects.create(course=other, number=1, title="Other lecture")
        document = self.upload()
        segment = PageSegment(
            document=document,
            page_number=1,
            segment_number=1,
            text="Text",
            lecture=other_lecture,
            topic=self.topic,
        )
        with self.assertRaises(Exception):
            segment.full_clean()

    def test_teacher_approval_and_correction_invalidate_student_readiness(self):
        document = self.upload()
        document.status = Document.Status.NEEDS_REVIEW
        document.save(update_fields=("status",))
        segment = PageSegment.objects.create(
            document=document,
            page_number=1,
            segment_number=1,
            text="A stack follows last-in first-out order.",
            lecture=self.lecture,
            topic=self.topic,
        )
        with self.assertRaisesMessage(Exception, "Verify or exclude every segment"):
            approve_document(document.pk, self.teacher)
        verify_segment(segment.pk, self.teacher)
        approve_document(document.pk, self.teacher)
        self.assertEqual(list(eligible_segments(course=self.course).values_list("pk", flat=True)), [segment.pk])
        segment.refresh_from_db()
        save_segment_review(segment, text="Corrected stack definition.", lecture=self.lecture, topic=self.topic)
        document.refresh_from_db()
        segment.refresh_from_db()
        self.assertEqual(document.status, Document.Status.NEEDS_REVIEW)
        self.assertIsNone(segment.verified_at)
        self.assertFalse(eligible_segments(course=self.course).exists())

    def test_exclusion_and_restore_return_ready_document_to_review(self):
        document = self.upload()
        document.status = Document.Status.NEEDS_REVIEW
        document.save(update_fields=("status",))
        segment = PageSegment.objects.create(
            document=document,
            page_number=1,
            segment_number=1,
            text="A stack follows last-in first-out order.",
            lecture=self.lecture,
            topic=self.topic,
        )
        verify_segment(segment.pk, self.teacher)
        approve_document(document.pk, self.teacher)
        exclude_segment(segment.pk, self.teacher, "Not suitable for study.")
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.NEEDS_REVIEW)
        with self.assertRaisesMessage(Exception, "At least one usable verified segment"):
            approve_document(document.pk, self.teacher)
        restore_segment(segment.pk, self.teacher)
        segment.refresh_from_db()
        self.assertFalse(segment.excluded)
        self.assertIsNone(segment.verified_at)
