import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document, LecturePresentation
from apps.courses.storage import PrivateDocumentStorage
from apps.ingestion.models import DocumentPage, MappingRevision, OutlineVersion, PageSegment, ProcessingJob


def pdf_bytes(pages=1, encrypted=False):
    with pymupdf.open() as pdf:
        for _ in range(pages):
            pdf.new_page().insert_text((50, 50), "Course material")
        if encrypted:
            return pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="reader", owner_pw="owner")
        return pdf.tobytes()


@override_settings(OPENAI_API_KEY="", HANDOUTS_PER_DAY=30)
class MaterialTests(AccountTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(PRIVATE_MEDIA_ROOT=self.folder))
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", PrivateDocumentStorage()))
        self.teacher = make_account("owner", Role.TEACHER)
        self.other = make_account("second", Role.TEACHER)
        self.course = Course.objects.create(code="CS1", title="Programming", created_by=self.teacher)
        self.foreign = Course.objects.create(code="CS2", title="Networks", created_by=self.other)
        self.client.force_login(self.teacher)
        self.library = reverse("courses:document_list")
        self.upload_url = reverse("courses:material_upload")
        self.pdf = pdf_bytes()

    def upload(self, name="notes.pdf", data=None, course=None):
        return self.client.post(self.upload_url, {
            "course": (course or self.course).pk, "title": "Week one", "document_type": "past_paper",
            "file": SimpleUploadedFile(name, self.pdf if data is None else data, "application/pdf"),
        })

    def url(self, action):
        return reverse("courses:document_" + action, args=[self.document.pk])

    def create_material(self):
        response = self.upload()
        self.document = Document.objects.get()
        self.assertRedirects(response, self.url("detail"))

    def test_single_upload_entry_for_all_material_types(self):
        library = self.client.get(self.library, {"course": self.course.pk})
        self.assertContains(library, "Upload Material", count=1)
        self.assertNotContains(library, "Upload PowerPoint")
        url = f"{self.upload_url}?course={self.course.pk}"
        self.assertContains(library, f'href="{url}"')
        page = self.client.get(url)
        self.assertEqual(page.context["form"]["course"].value(), str(self.course.pk))
        self.assertContains(page, 'type="file"', count=1)
        self.assertContains(page, 'accept=".pdf,application/pdf"')
        for kind, label in Document.DocumentType.choices:
            self.assertContains(page, f'value="{kind}"')
            self.assertContains(page, label)

    def test_mismatched_file_types_cannot_bypass_validation(self):
        for kind, name in [("pptx", "notes.pdf"), ("handout", "slides.pptx")]:
            response = self.client.post(self.upload_url, {
                "course": self.course.pk, "document_type": kind, "file": SimpleUploadedFile(name, self.pdf),
            })
            self.assertIn("file", response.context["form"].errors)
            self.assertEqual(response.context["form"]["document_type"].value(), kind)
        self.assertFalse(Document.objects.exists())

    def test_document_title_defaults_and_custom_title(self):
        self.assertContains(self.client.get(self.upload_url), 'value="Handouts"')
        for kind, label in Document.DocumentType.choices:
            form = self.client.get(self.upload_url, {"type": kind}).context["form"]
            self.assertEqual(form["title"].value(), label)
        self.assertContains(self.client.get(reverse("courses:course_outlines", args=[self.course.pk])),
                            'value="Outline"')
        self.create_material()
        self.assertEqual(self.document.title, "Week one")

    def test_dashboard_library_private_preview_and_download(self):
        self.assertContains(self.client.get(reverse("accounts:teacher_dashboard")), self.library)
        self.assertContains(self.client.get(self.upload_url), 'enctype="multipart/form-data"')
        self.create_material()
        self.assertContains(self.client.get(self.library), "Week one")
        self.assertContains(self.client.get(self.library), '<span class="text-secondary">1 material</span>', html=True)
        self.assertContains(self.client.get(self.url("detail")), hashlib.sha256(self.pdf).hexdigest())
        self.assertNotIn("notes.pdf", self.document.file.name)
        self.assertTrue(Path(self.document.file.path).is_relative_to(self.folder))
        with self.assertRaises(ValueError):
            _ = self.document.file.url
        for action, disposition in [("preview", "inline"), ("download", "attachment")]:
            response = self.client.get(self.url(action))
            self.assertEqual(response["Content-Type"], "application/pdf")
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
            self.assertEqual(response["Cross-Origin-Resource-Policy"], "same-origin")
            self.assertNotIn("Content-Security-Policy", response)
            self.assertTrue(response["Content-Disposition"].startswith(disposition))
            self.assertEqual(b"".join(response.streaming_content), self.pdf)
            response.close()

    def test_duplicate_detection_includes_archived_files_but_is_per_course(self):
        self.create_material()
        self.client.post(self.url("archive"))
        self.assertRedirects(self.upload("renamed.pdf"), self.url("detail"))
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, Document.Status.UPLOADED)
        second = Course.objects.create(code="CS3", title="Data", created_by=self.teacher)
        self.assertEqual(self.upload(course=second).status_code, 302)
        self.assertEqual(Document.objects.count(), 2)
        self.assertEqual(len(list(self.folder.rglob("*.pdf"))), 2)

    @override_settings(PDF_MAX_PAGES=1, PAST_PAPER_MAX_SIZE_MB=1)
    def test_invalid_documents_are_not_stored(self):
        for name, data in [
            ("fake.pdf", b"not a pdf"), ("empty.pdf", b""), ("wrong.txt", self.pdf),
            ("broken.pdf", b"%PDF-broken"), ("locked.pdf", pdf_bytes(encrypted=True)),
            ("large.pdf", self.pdf + bytes(1024 * 1024)), ("long.pdf", pdf_bytes(2)),
        ]:
            with self.subTest(name=name):
                response = self.upload(name, data)
                self.assertIn("file", response.context["form"].errors)
        self.assertFalse(Document.objects.exists())
        self.assertFalse(list(self.folder.rglob("*.pdf")))

    def test_database_failure_cleans_up_file(self):
        with patch.object(Document, "save", side_effect=IntegrityError):
            self.assertContains(self.upload(), "Check for a duplicate")
        self.assertFalse(list(self.folder.rglob("*.pdf")))

    def test_other_teachers_students_and_anonymous_users_cannot_access_materials(self):
        self.create_material()
        self.assertIn("course", self.upload(course=self.foreign).context["form"].errors)
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(self.library), "Week one")
        for action in ("detail", "download", "preview", "confirm_delete"):
            self.assertEqual(self.client.get(self.url(action), HTTP_ACCEPT="application/pdf").status_code, 404)
        for action in ("archive", "restore", "delete"):
            self.assertEqual(self.client.post(self.url(action), {"confirm": "delete"}).status_code, 404)
        self.client.force_login(make_account("learner", Role.STUDENT))
        for url in (self.library, self.upload_url, self.url("preview"), self.url("download")):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(self.url("archive")).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url("preview")),
                             reverse("accounts:login") + "?next=" + self.url("preview"))

    def test_busy_material_cannot_be_archived_or_deleted_without_confirmation(self):
        self.create_material()
        ProcessingJob.objects.create(document=self.document)
        self.assertContains(self.client.get(self.url("confirm_delete")), "Stop processing and delete")
        self.client.post(self.url("archive"))
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, Document.Status.UPLOADED)
        self.client.post(self.url("delete"))
        self.assertTrue(self.document.processing_jobs.exists())
        self.course.is_active = False
        self.course.save()
        self.assertEqual(self.client.post(self.url("archive")).status_code, 403)
        self.assertEqual(self.client.post(self.url("delete"), {"confirm": "delete"}).status_code, 403)
        self.assertIn("course", self.upload().context["form"].errors)

    def test_delete_pending_job_only_after_commit(self):
        self.create_material()
        job = ProcessingJob.objects.create(document=self.document)
        path = Path(self.document.file.path)
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                self.client.post(self.url("delete"), {"confirm": "delete"})
                transaction.set_rollback(True)
        self.assertTrue(path.exists())
        self.assertTrue(ProcessingJob.objects.filter(pk=job.pk, status="pending").exists())
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url("delete"), {"confirm": "delete"})
        self.assertRedirects(response, self.library)
        self.assertFalse(path.exists())
        self.assertFalse(ProcessingJob.objects.filter(pk=job.pk).exists())
        self.assertFalse(Document.objects.filter(pk=self.document.pk).exists())

    def test_unapproved_material_can_be_deleted_after_processing(self):
        self.create_material()
        self.document.status = Document.Status.NEEDS_REVIEW
        self.document.save(update_fields=["status"])
        job = ProcessingJob.objects.create(document=self.document, status=ProcessingJob.Status.SUCCEEDED)
        path = Path(self.document.file.path)
        self.assertContains(self.client.get(self.url("confirm_delete")), "Archive and continue")
        response = self.client.post(self.url("archive"), {"continue": "delete"}, follow=True)
        self.assertContains(response, "Delete permanently")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url("delete"), {"confirm": "delete"})
        self.assertRedirects(response, self.library)
        self.assertFalse(Document.objects.filter(pk=self.document.pk).exists())
        self.assertFalse(ProcessingJob.objects.filter(pk=job.pk).exists())
        self.assertFalse(path.exists())

    def test_list_delete_button_stages_archival_before_confirmation(self):
        self.create_material()
        url = self.url("confirm_delete")
        self.assertContains(self.client.get(self.library), f'href="{url}"')
        self.assertContains(self.client.get(url), "Archive and continue")
        self.assertTrue(Document.objects.filter(status="uploaded").exists())
        response = self.client.post(self.url("archive"), {"continue": "delete"}, follow=True)
        self.assertRedirects(response, url)
        self.assertContains(response, "Delete permanently")
        self.assertTrue(Document.objects.filter(status="archived").exists())
        self.assertTrue(Path(self.document.file.path).exists())

    def test_restore_preserves_status_and_delete_requires_confirmation_and_commit(self):
        self.create_material()
        path = Path(self.document.file.path)
        self.document.status = Document.Status.NEEDS_REVIEW
        self.document.save()
        for action in ("archive", "restore", "delete"):
            self.assertEqual(self.client.get(self.url(action)).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.teacher)
        self.assertEqual(csrf_client.post(self.url("archive")).status_code, 403)
        self.client.post(self.url("delete"), {"confirm": "delete"})
        self.client.post(self.url("archive"))
        self.client.post(self.url("restore"))
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, Document.Status.NEEDS_REVIEW)
        self.client.post(self.url("archive"))
        self.client.post(self.url("delete"))
        self.assertTrue(Document.objects.filter(status="archived").exists())
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                self.client.post(self.url("delete"), {"confirm": "delete"})
                transaction.set_rollback(True)
        self.assertTrue(path.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url("delete"), {"confirm": "delete"})
            self.assertTrue(path.exists())
        self.assertFalse(path.exists())
        self.assertFalse(Document.objects.exists())
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())

    def test_protected_history_blocks_deletion(self):
        self.create_material()
        page = DocumentPage.objects.create(document=self.document, physical_page_number=1)
        segment = PageSegment.objects.create(page=page, sequence=1, content="Example")
        MappingRevision.objects.create(segment=segment, change_reason="Reviewed")
        self.client.post(self.url("archive"))
        response = self.client.post(self.url("delete"), {"confirm": "delete"}, follow=True)
        self.assertContains(response, "protected references")
        self.assertTrue(Path(self.document.file.path).exists())

    def test_course_delete_requires_owner_confirmation_and_csrf(self):
        self.create_material()
        url = reverse("courses:course_delete", args=[self.course.pk])
        page = self.client.get(url)
        self.assertContains(page, "Yes, delete course")
        self.assertContains(page, self.course.code)
        self.assertContains(page, "1 course material")
        self.assertContains(page, reverse("courses:course_list"))
        self.assertContains(self.client.post(url), "Yes, delete course")
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.teacher)
        self.assertEqual(csrf.post(url, {"confirm": "delete"}).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {"confirm": "delete"}).status_code, 404)
        self.client.force_login(make_account("learner", Role.STUDENT))
        self.assertEqual(self.client.post(url, {"confirm": "delete"}).status_code, 403)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        self.assertTrue(Path(self.document.file.path).exists())

    def test_confirmed_course_delete_removes_all_related_content_after_commit(self):
        self.create_material()
        student = make_account("learner", Role.STUDENT)
        self.course.students.add(student)
        lecture = self.course.lectures.create(number=1, title="Loops")
        topic = lecture.topics.create(title="While")
        page = DocumentPage.objects.create(document=self.document, physical_page_number=1)
        segment = PageSegment.objects.create(page=page, sequence=1, content="Notes", lecture=lecture, topic=topic)
        revision = MappingRevision.objects.create(segment=segment, change_reason="Reviewed")
        outline = OutlineVersion.objects.create(document=self.document, version=1, payload={}, digest="a" * 64)
        self.document.status = Document.Status.PROCESSING
        self.document.save(update_fields=["status"])
        job = self.document.processing_jobs.create(status="running", worker_token="active")
        slides = self.course.documents.create(
            uploaded_by=self.teacher, document_type="pptx", status="archived", file_hash="b" * 64,
            original_filename="slides.pptx", file=SimpleUploadedFile("slides.pptx", b"slides"),
            total_pages=1, file_size=6,
        )
        presentation = LecturePresentation.objects.create(document=slides, lecture=lecture, total_slides=1)
        slide = presentation.slides.create(slide_number=1, extracted_text="Slide")
        files = [Path(doc.file.path) for doc in (self.document, slides)]
        self.course.is_active = False
        self.course.save()
        url = reverse("courses:course_delete", args=[self.course.pk])
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                self.client.post(url, {"confirm": "delete"})
                transaction.set_rollback(True)
        self.assertTrue(MappingRevision.objects.filter(pk=revision.pk).exists())
        self.assertTrue(all(path.exists() for path in files))
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {"confirm": "delete"})
            self.assertTrue(all(path.exists() for path in files))
        self.assertRedirects(response, reverse("courses:course_list"))
        self.assertFalse(any(path.exists() for path in files))
        for obj in (self.course, self.document, lecture, topic, page, segment, revision, outline,
                    job, slides, presentation, slide):
            self.assertFalse(type(obj).objects.filter(pk=obj.pk).exists())
        self.foreign.refresh_from_db()
        self.teacher.refresh_from_db()
        student.refresh_from_db()
        self.assertFalse(student.enrolled_courses.exists())

    def test_course_delete_preserves_another_courses_shared_file(self):
        self.create_material()
        other = self.foreign.documents.create(
            uploaded_by=self.other, file=self.document.file.name, file_hash=self.document.file_hash,
            original_filename="shared.pdf", total_pages=1, file_size=len(self.pdf),
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("courses:course_delete", args=[self.course.pk]), {"confirm": "delete"})
        other.refresh_from_db()
        self.assertTrue(Path(other.file.path).exists())
        self.assertFalse(Course.objects.filter(pk=self.course.pk).exists())

    def test_library_filtering_and_pagination(self):
        self.create_material()
        for index in range(12):
            Document.objects.create(course=self.course, uploaded_by=self.teacher, original_filename=f"{index}.pdf",
                                    file=f"{index}.pdf", file_size=100, total_pages=1, file_hash=f"{index:064x}")
        response = self.client.get(self.library, {"q": "Programming"})
        self.assertContains(response, "Next")
        self.assertContains(response, "1&ndash;12 of")
        self.assertContains(response, "q=Programming")
        self.assertContains(self.client.get(self.library, {"page": 2}), "Week one")
        self.assertNotContains(self.client.get(self.library, {"status": "archived"}), "Week one")
        self.assertNotContains(self.client.get(self.library, {"type": "handout"}), "Week one")
        self.assertContains(self.client.get(self.library, {"q": "notes.pdf"}), "Week one")
