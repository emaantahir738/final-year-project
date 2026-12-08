from django.test import TestCase

# Create your tests here.
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.courses.models import (
    Course,
    Lecture,
    Topic,
    Document,
)

from .models import (
    DocumentPage,
    PageSegment,
    ProcessingJob,
    MappingRevision,
)


User = get_user_model()


class IngestionModelTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.user = User.objects.create(
            **{
                User.USERNAME_FIELD:
                    "teacher@example.com"
            }
        )

        cls.course = Course.objects.create(
            code="CS201",
            title="Introduction to Programming",
            created_by=cls.user,
        )

        cls.lecture1 = Lecture.objects.create(
            course=cls.course,
            number=1,
            title="Introduction",
        )

        cls.lecture2 = Lecture.objects.create(
            course=cls.course,
            number=2,
            title="Programming Fundamentals",
        )

        cls.topic1 = Topic.objects.create(
            lecture=cls.lecture1,
            title="Introduction",
            sequence=1,
        )

        cls.topic2 = Topic.objects.create(
            lecture=cls.lecture2,
            title="Variables",
            sequence=1,
        )

        cls.document = Document.objects.create(
            course=cls.course,
            uploaded_by=cls.user,
            original_filename="test.pdf",
            file="handouts/test.pdf",
            file_hash="a" * 64,
            file_size=1024,
            total_pages=3,
        )

        cls.page = DocumentPage.objects.create(
            document=cls.document,
            physical_page_number=1,
            page_type=DocumentPage.PageType.ACADEMIC,
        )

    def test_document_page_relationship(self):

        self.assertEqual(
            self.page.document,
            self.document,
        )

    def test_duplicate_document_page(self):

        with self.assertRaises(IntegrityError):

            with transaction.atomic():

                DocumentPage.objects.create(
                    document=self.document,
                    physical_page_number=1,
                )

    def test_page_number_outside_document(self):

        page = DocumentPage(
            document=self.document,
            physical_page_number=10,
        )

        with self.assertRaises(ValidationError):

            page.full_clean()

    def test_duplicate_document_hash(self):

        with self.assertRaises(IntegrityError):

            with transaction.atomic():

                Document.objects.create(
                    course=self.course,
                    uploaded_by=self.user,
                    original_filename="duplicate.pdf",
                    file="handouts/duplicate.pdf",
                    file_hash="a" * 64,
                    file_size=1024,
                    total_pages=3,
                )

    def test_valid_page_segment(self):

        segment = PageSegment(
            page=self.page,
            lecture=self.lecture2,
            topic=self.topic2,
            sequence=1,
            content="A variable stores data.",
        )

        segment.full_clean()
        segment.save()

        self.assertEqual(
            segment.topic,
            self.topic2,
        )

    def test_topic_lecture_mismatch(self):

        segment = PageSegment(
            page=self.page,
            lecture=self.lecture1,
            topic=self.topic2,
            sequence=1,
            content="Invalid topic association.",
        )

        with self.assertRaises(ValidationError):

            segment.full_clean()

    def test_cross_course_lecture_mapping(self):

        another_course = Course.objects.create(
            code="CS301",
            title="Data Structures",
            created_by=self.user,
        )

        another_lecture = Lecture.objects.create(
            course=another_course,
            number=1,
            title="Introduction",
        )

        segment = PageSegment(
            page=self.page,
            lecture=another_lecture,
            sequence=1,
            content="Invalid cross-course association.",
        )

        with self.assertRaises(ValidationError):

            segment.full_clean()

    def test_multiple_segments_per_page(self):

        PageSegment.objects.create(
            page=self.page,
            lecture=self.lecture1,
            topic=self.topic1,
            sequence=1,
            content="Introduction content.",
        )

        PageSegment.objects.create(
            page=self.page,
            lecture=self.lecture2,
            topic=self.topic2,
            sequence=2,
            content="Variables content.",
        )

        self.assertEqual(
            self.page.segments.count(),
            2,
        )

    def test_invalid_confidence_score(self):

        segment = PageSegment(
            page=self.page,
            sequence=1,
            content="Sample content.",
            topic_confidence=1.5,
        )

        with self.assertRaises(ValidationError):

            segment.full_clean()

    def test_structural_segment_without_topic(self):

        segment = PageSegment(
            page=self.page,
            lecture=self.lecture1,
            sequence=1,
            content="Summary of Lecture 1.",
            content_type=PageSegment.ContentType.SUMMARY,
        )

        segment.full_clean()
        segment.save()

        self.assertIsNone(segment.topic)

    def test_excluded_segment_requires_reason(self):

        segment = PageSegment(
            page=self.page,
            sequence=1,
            content="Sample content.",
            review_status=(
                PageSegment.ReviewStatus.EXCLUDED
            ),
        )

        with self.assertRaises(ValidationError):

            segment.full_clean()

    def test_processing_job_creation(self):

        job = ProcessingJob.objects.create(
            document=self.document,
        )

        self.assertEqual(
            job.status,
            ProcessingJob.Status.PENDING,
        )

        self.assertEqual(
            job.progress,
            0,
        )

    def test_duplicate_active_processing_job(self):

        ProcessingJob.objects.create(
            document=self.document,
        )

        with self.assertRaises(IntegrityError):

            with transaction.atomic():

                ProcessingJob.objects.create(
                    document=self.document,
                )

    def test_completed_job_allows_new_job(self):

        ProcessingJob.objects.create(
            document=self.document,
            status=ProcessingJob.Status.SUCCEEDED,
            progress=100,
        )

        new_job = ProcessingJob.objects.create(
            document=self.document,
        )

        self.assertEqual(
            new_job.status,
            ProcessingJob.Status.PENDING,
        )

    def test_ready_document_requires_approval(self):

        self.document.status = Document.Status.READY

        with self.assertRaises(IntegrityError):

            with transaction.atomic():

                self.document.save()

    def test_mapping_revision_creation(self):

        segment = PageSegment.objects.create(
            page=self.page,
            lecture=self.lecture2,
            topic=self.topic2,
            sequence=1,
            content="A variable stores data.",
        )

        revision = MappingRevision.objects.create(
            segment=segment,
            previous_mapping={
                "topic_id": None,
            },
            new_mapping={
                "topic_id": self.topic2.id,
            },
            changed_by=self.user,
            change_source=(
                MappingRevision.ChangeSource.TEACHER
            ),
            change_reason="Corrected topic association.",
        )

        self.assertEqual(
            segment.mapping_revisions.count(),
            1,
        )

        self.assertEqual(
            revision.segment,
            segment,
        )