from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.support import Role, make_account
from apps.courses.models import Course, Document, Lecture, LecturePresentation, PresentationSlide, Topic
from apps.courses.storage import PrivateDocumentStorage
from apps.ingestion.models import DocumentPage, MappingRevision, OutlineVersion, PageSegment, ProcessingJob


class CourseDeletionTests(TestCase):
    def setUp(self):
        self.teacher = make_account("course-delete-owner", Role.TEACHER)
        self.course = Course.objects.create(
            code="DELETE1",
            title="Course to delete",
            created_by=self.teacher,
        )
        self.client = Client()
        self.client.force_login(self.teacher)
        self.url = reverse("courses:course_delete", args=[self.course.pk])
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(PRIVATE_MEDIA_ROOT=root))
        self.storage = PrivateDocumentStorage()
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", self.storage))

    def material(self, kind, index, **kwargs):
        name = f"file-{index}.pptx" if kind == "pptx" else f"file-{index}.pdf"
        return self.course.documents.create(
            uploaded_by=self.teacher, document_type=kind, original_filename=name,
            file=SimpleUploadedFile(name, b"content"), file_hash=f"{index:064x}",
            file_size=7, total_pages=1, **kwargs,
        )

    def test_delete_includes_all_upload_types_history_slides_and_verified_content(self):
        outline = self.material("outline", 1, status="ready", approved_at=timezone.now(), approved_by=self.teacher)
        outline.outlines.create(version=1, payload={}, digest="b" * 64)
        outline.processing_jobs.create(status="succeeded", processing_report={"draft": {}})
        self.material("handout", 2, status="archived")
        self.material("past_paper", 3)
        self.material("lecture", 4)
        self.material("other", 5)
        slides = self.material("pptx", 6, status="needs_review")
        lecture = self.course.lectures.create(number=1, title="One", is_verified=True)
        lecture.topics.create(title="Approved topic", is_verified=True)
        lecture.topics.create(title="Pending topic", sequence=2)
        presentation = LecturePresentation.objects.create(document=slides, lecture=lecture, total_slides=1)
        presentation.slides.create(slide_number=1, extracted_text="Example")
        paths = list(self.course.documents.values_list("file", flat=True))
        self.assertEqual(len(paths), 6)
        self.assertContains(self.client.get(self.url), "including archived files")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url, {"confirm": "delete"})
            self.assertTrue(all(self.storage.exists(name) for name in paths))
        self.assertFalse(any(self.storage.exists(name) for name in paths))
        for model in (Course, Document, OutlineVersion, ProcessingJob, Lecture, Topic, LecturePresentation, PresentationSlide):
            with self.subTest(model=model.__name__):
                self.assertFalse(model.objects.exists())

    def test_rollback_keeps_course_and_files(self):
        outline = self.material("outline", 1)
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                self.client.post(self.url, {"confirm": "delete"})
                transaction.set_rollback(True)
        self.assertTrue(self.course.documents.filter(pk=outline.pk).exists())
        self.assertTrue(self.storage.exists(outline.file.name))

    def test_only_owner_can_delete_and_shared_files_survive(self):
        outline = self.material("outline", 1)
        other = make_account("other-owner", Role.TEACHER)
        second = Course.objects.create(code="KEEP", title="Other course", created_by=other)
        shared = second.documents.create(
            uploaded_by=other, original_filename="copy.pdf", file=outline.file.name,
            file_hash=outline.file_hash, file_size=7, total_pages=1,
        )
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url, {"confirm": "delete"}).status_code, 404)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(self.url), "Yes, delete course")
        self.client.post(self.url)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url, {"confirm": "delete"})
        self.assertFalse(Course.objects.filter(pk=self.course.pk).exists())
        self.assertTrue(second.documents.filter(pk=shared.pk).exists())
        self.assertTrue(self.storage.exists(shared.file.name))

    def test_one_storage_failure_does_not_block_other_files(self):
        outline = self.material("outline", 1)
        handout = self.material("handout", 2)
        delete = self.storage.delete

        def remove(name):
            if name == outline.file.name:
                raise PermissionError("file in use")
            delete(name)

        with patch.object(self.storage, "delete", side_effect=remove), self.assertLogs("apps.courses.materials"):
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.url, {"confirm": "delete"})
        self.assertFalse(self.storage.exists(handout.file.name))
        self.assertTrue(self.storage.exists(outline.file.name))

    def test_course_deletion_removes_protected_documents_and_content(self):
        document = Document.objects.create(
            course=self.course,
            uploaded_by=self.teacher,
            original_filename="handout.pdf",
            file="handouts/course_1/handout.pdf",
            file_hash="a" * 64,
            file_size=1,
            total_pages=1,
        )
        lecture = Lecture.objects.create(course=self.course, number=1, title="One")
        topic = Topic.objects.create(lecture=lecture, title="Topic", normalized_title="topic")
        page = DocumentPage.objects.create(document=document, physical_page_number=1)
        segment = PageSegment.objects.create(
            page=page,
            lecture=lecture,
            topic=topic,
            sequence=1,
            content="Reviewed content",
        )
        MappingRevision.objects.create(segment=segment, change_reason="Reviewed")

        response = self.client.post(
            reverse("courses:course_delete", args=[self.course.pk]),
            {"confirm": "delete"}, follow=True,
        )

        self.assertRedirects(response, reverse("courses:course_list"))
        self.assertFalse(Course.objects.filter(pk=self.course.pk).exists())
        self.assertFalse(Document.objects.filter(pk=document.pk).exists())
        self.assertFalse(Lecture.objects.filter(pk=lecture.pk).exists())
        self.assertFalse(Topic.objects.filter(pk=topic.pk).exists())
        self.assertFalse(DocumentPage.objects.filter(pk=page.pk).exists())
        self.assertFalse(PageSegment.objects.filter(pk=segment.pk).exists())
        self.assertFalse(MappingRevision.objects.filter(segment=segment).exists())
        self.assertContains(response, "Course DELETE1 deleted successfully.")

    def test_course_file_is_removed_after_successful_deletion(self):
        storage = PrivateDocumentStorage()
        with patch.object(Document._meta.get_field("file"), "storage", storage):
            document = Document.objects.create(
                course=self.course,
                uploaded_by=self.teacher,
                original_filename="handout.pdf",
                file="handouts/course_1/handout.pdf",
                file_hash="b" * 64,
                file_size=1,
                total_pages=1,
            )
            with patch.object(storage, "delete") as delete_file:
                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(self.url, {"confirm": "delete"})

            delete_file.assert_called_once_with("handouts/course_1/handout.pdf")
