from unittest.mock import AsyncMock, patch

import pymupdf
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from .services.past_exams import ExamBatch


@override_settings(OPENAI_API_KEY="test", HANDOUT_QUEUE=False, HANDOUTS_PER_DAY=10)
class PastExamTests(AccountTestCase):
    def setUp(self):
        teacher = make_account("exam-owner", Role.TEACHER)
        self.client.force_login(teacher)
        self.course = Course.objects.create(code="CS", title="Programming", created_by=teacher)
        self.loops = self.course.lectures.create(number=1, title="Loops", description="Original notes")
        self.lists = self.course.lectures.create(number=2, title="Lists")
        self.lists.topics.create(title="Indexing")
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", InMemoryStorage()))
        self.detail = reverse("courses:course_detail", args=[self.course.pk])
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((50, 50), "Q1. How often does a loop run for i = 0, 1, 2?")
            pdf.new_page().insert_text((50, 50), "Q2. What is [4, 9][1]?\nQ3. Label the missing diagram.")
            self.data = pdf.tobytes()
        client = self.enterContext(patch("apps.ingestion.services.handouts.AsyncOpenAI"))
        self.parse = AsyncMock()
        client.return_value.__aenter__.return_value.responses.parse = self.parse
        self.parse.return_value.status = "completed"
        self.parse.return_value.output_parsed = ExamBatch(
            solutions=[
                dict(first_line=1, last_line=1, lecture_number=1,
                     steps=["Count the values from zero to two.", "Each value runs the body once."],
                     answer="Three iterations."),
                dict(first_line=2, last_line=2, lecture_number=2,
                     steps=["Index zero is the first element.", "Index one selects the second element."],
                     answer="9"),
            ],
            omitted=[dict(first_line=3, last_line=3, reason="The diagram is missing.")],
        )

    def upload(self, name="midterm.pdf"):
        return self.client.post(reverse("courses:material_upload"), {
            "course": self.course.pk, "document_type": "past_paper",
            "file": SimpleUploadedFile(name, self.data, "application/pdf"),
        }, follow=True)

    def review(self, **fields):
        paper = self.course.documents.get()
        return self.client.post(reverse("courses:approve_handout", args=[self.course.pk, paper.pk]), {
            "job": paper.processing_jobs.latest("pk").pk, **fields,
        }, follow=True)

    @override_settings(HANDOUTS_PER_DAY=1)
    def test_question_wording_placement_approval_and_repeat_upload(self):
        response = self.upload()
        self.assertContains(response, "Approve solved examples")
        self.assertContains(response, "The diagram is missing.")
        self.assertContains(response, "Solved past exam questions &middot; Draft", count=2)
        self.assertIn("Indexing", self.parse.call_args.kwargs["input"])
        self.assertFalse(self.course.lectures.get(number=1).solved_examples)
        self.assertContains(self.upload("renamed.pdf"), "Approve solved examples")
        response = self.review(reviewed="yes")
        self.assertContains(response, "Three iterations.", count=1)
        self.assertContains(response, "midterm.pdf &middot; Page 2")
        self.assertNotContains(response, "Label the missing diagram")
        self.loops.refresh_from_db()
        self.lists.refresh_from_db()
        self.assertEqual(self.loops.description, "Original notes")
        self.assertEqual(self.loops.solved_examples[0]["question"], "Q1. How often does a loop run for i = 0, 1, 2?")
        self.assertEqual(self.lists.solved_examples[0]["question"], "Q2. What is [4, 9][1]?")
        self.assertEqual(self.lists.solved_examples[0]["answer"], "9")
        self.upload()
        self.parse.assert_called_once()
        self.assertEqual(self.course.documents.get().processing_jobs.count(), 1)

    @override_settings(HANDOUT_QUEUE=True)
    def test_worker_and_discard(self):
        self.assertContains(self.upload(), "Past paper queued")
        self.parse.assert_not_called()
        call_command("process_handouts", once=True)
        self.assertContains(self.client.get(self.detail), "Approve solved examples")
        self.review(discard="yes")
        self.assertNotContains(self.client.get(self.detail), "Three iterations.")
        self.assertFalse(self.course.lectures.get(number=1).solved_examples)

    def test_invalid_question_range_and_stale_lecture_leave_notes_intact(self):
        item = self.parse.return_value.output_parsed.solutions[1]
        item.last_line = 99
        self.assertContains(self.upload(), "could not be verified")
        self.assertEqual(self.course.documents.get().status, Document.Status.FAILED)
        item.last_line = 2
        self.upload()
        self.lists.title = "New subject"
        self.lists.save()
        self.assertContains(self.review(reviewed="yes"), "changed during review")
        self.assertFalse(self.course.lectures.get(number=1).solved_examples)

    def test_paper_without_lectures_stays_available(self):
        self.course.lectures.all().delete()
        self.assertContains(self.upload(), "Past paper saved")
        self.parse.assert_not_called()
        self.assertEqual(self.course.documents.get().status, Document.Status.UPLOADED)
