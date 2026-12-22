from unittest.mock import AsyncMock, patch

from django.core.files.storage import InMemoryStorage
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, make_account, Role
from apps.ingestion.services.mcqs import QuestionSet
from apps.ingestion.test_handouts import handout
from ..materials import store_pdf
from ..models import Course, Document, MCQ


@override_settings(OPENAI_API_KEY="test", MCQ_REQUESTS_PER_DAY=60)
class MCQTests(AccountTestCase):
    def setUp(self):
        self.teacher = make_account("author", Role.TEACHER)
        self.client.force_login(self.teacher)
        self.course = Course.objects.create(code="CS", title="Computing", created_by=self.teacher)
        self.lecture = self.course.lectures.create(number=1, title="Loops", description="Iteration")
        self.url = reverse("courses:lecture_mcqs", args=[self.course.pk, self.lecture.pk])
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", InMemoryStorage()))
        self.paper, _, _ = store_pdf(self.teacher, {
            "course": self.course, "title": "Midterm", "document_type": "past_paper", "file": handout(),
        })
        client = self.enterContext(patch("apps.ingestion.services.handouts.AsyncOpenAI"))
        self.parse = AsyncMock()
        client.return_value.__aenter__.return_value.responses.parse = self.parse
        self.parse.return_value.status = "completed"
        self.output(1)

    def output(self, count, start=1):
        self.parse.return_value.output_parsed = QuestionSet(questions=[
            dict(question=f"Loop result {i}?", option_a="Zero", option_b="One",
                 option_c="Two", option_d="Three", correct_answer="B", explanation="Runs once.")
            for i in range(start, start + count)
        ])

    def post(self, source="lecture", count=1):
        return self.client.post(self.url, {"source": source, "count": count, "consent": "on"}, follow=True)

    def test_non_english_options_block_generation_and_legacy_approval(self):
        self.parse.return_value.output_parsed.questions[0].option_c = "दो"
        self.post()
        self.assertFalse(self.lecture.mcqs.exists())
        self.output(1)
        self.post()
        question = self.lecture.mcqs.get()
        self.lecture.mcqs.update(option_a="শূন্য")
        self.client.post(reverse("courses:review_mcq", args=[question.pk]), {"action": "approve"})
        question.refresh_from_db()
        self.assertFalse(question.is_approved)

    def test_lecture_generation_and_review(self):
        self.assertContains(self.client.get(reverse("courses:mcqs")), "Computing")
        self.assertContains(self.client.get(reverse("courses:course_mcqs", args=[self.course.pk])), "Loops")
        self.assertContains(self.post(), "Correct answer B")
        self.assertIn("Iteration", self.parse.call_args.kwargs["input"])
        self.assertNotIn("First section", self.parse.call_args.kwargs["input"])
        question = self.lecture.mcqs.get()
        self.assertFalse(question.is_approved)
        self.assertEqual(dict(question.options)[question.correct_answer], "One")
        self.assertIsNone(question.past_paper)
        self.client.post(reverse("courses:review_mcq", args=[question.pk]), {"action": "approve"})
        question.refresh_from_db()
        self.assertTrue(question.is_approved)

    def test_past_paper_and_lecture_share_limit_and_reuse_deleted_slot(self):
        self.output(19)
        self.post(self.paper.pk, 19)
        self.assertIn("First section", self.parse.call_args.kwargs["input"])
        self.assertEqual(self.lecture.mcqs.filter(past_paper=self.paper).count(), 19)
        self.output(1, 20)
        self.post(count=2)
        self.assertEqual(self.parse.call_count, 1)
        self.post()
        self.post()
        self.assertEqual(self.parse.call_count, 2)
        self.assertEqual(self.lecture.mcqs.count(), 20)
        review = reverse("courses:review_mcq", args=[self.lecture.mcqs.get(slot=3).pk])
        self.client.post(review, {"action": "delete"})
        self.output(1, 21)
        self.post()
        self.assertEqual(self.lecture.mcqs.get(slot=3).question, "Loop result 21?")
        self.paper.delete()
        self.assertEqual(self.lecture.mcqs.count(), 20)

    def test_database_constraints(self):
        self.post()
        question = MCQ.objects.get()
        for changes in ({"slot": 21}, {"slot": 0}, {"correct_answer": "E"}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                MCQ.objects.filter(pk=question.pk).update(**changes)
        question.pk = None
        question.fingerprint = "x" * 64
        with self.assertRaises(IntegrityError), transaction.atomic():
            question.save()

    def test_reject_invalid_sources_and_missing_consent(self):
        self.client.post(self.url, {"source": "lecture", "count": 1})
        self.paper.status = Document.Status.ARCHIVED
        self.paper.save()
        self.post(self.paper.pk)
        self.paper.status = Document.Status.UPLOADED
        self.paper.document_type = Document.DocumentType.HANDOUT
        self.paper.save()
        self.post(self.paper.pk)
        self.paper.course = Course.objects.create(code="IT", title="Other", created_by=self.teacher)
        self.paper.document_type = Document.DocumentType.PAST_PAPER
        self.paper.save()
        self.post(self.paper.pk)
        self.parse.assert_not_called()

    def test_no_partial_or_duplicate_questions(self):
        self.post(count=2)
        self.assertFalse(MCQ.objects.exists())
        self.output(2)
        self.parse.return_value.output_parsed.questions[1].option_a = " ONE "
        self.post(count=2)
        self.assertFalse(MCQ.objects.exists())
        self.output(1)
        self.post()
        self.post()
        self.assertEqual(MCQ.objects.count(), 1)

    def test_no_verbatim_exam_questions(self):
        self.parse.return_value.output_parsed.questions[0].question = "FIRST  section"
        self.assertContains(self.post(self.paper.pk), "repeats the past exam")
        self.assertFalse(MCQ.objects.exists())

    def test_private_bank(self):
        self.post()
        review = reverse("courses:review_mcq", args=[MCQ.objects.get().pk])
        for role in (Role.STUDENT, Role.TEACHER):
            self.client.force_login(make_account(role.lower(), role))
            self.assertNotContains(self.client.get(self.url, follow=True), "Correct answer B",
                                   status_code=403 if role == Role.STUDENT else 200)
            self.client.post(review, {"action": "delete"})
        self.assertEqual(MCQ.objects.count(), 1)
