from unittest.mock import patch

from django.core.files.storage import InMemoryStorage
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from openai import OpenAIError

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from .services.handouts import Outline
from .test_handouts import handout


@override_settings(OPENAI_API_KEY="test", HANDOUT_QUEUE=False, HANDOUTS_PER_DAY=10)
class OutlineGenerationTests(AccountTestCase):
    def setUp(self):
        self.teacher = make_account("author", Role.TEACHER)
        self.client.force_login(self.teacher)
        self.course = Course.objects.create(code="CS", title="Computing", created_by=self.teacher)
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", InMemoryStorage()))
        self.client.post(reverse("courses:material_upload"), {
            "course": self.course.pk, "document_type": "outline", "file": handout(),
        })
        self.doc = self.course.documents.get()
        self.generate = reverse("courses:create_outline_content", args=[self.doc.pk])
        self.approve = reverse("courses:approve_handout", args=[self.course.pk, self.doc.pk])
        self.detail = reverse("courses:course_detail", args=[self.course.pk])
        self.outlines = reverse("courses:course_outlines", args=[self.course.pk])
        client = self.enterContext(patch("apps.ingestion.services.handouts.OpenAI"))
        self.parse = client.return_value.__enter__.return_value.responses.parse
        self.parse.return_value.status = "completed"
        self.parse.return_value.output_parsed = Outline(lectures=[
            {"title": "Loops", "description": "Iteration", "topics": [
                {"title": "For", "description": "Count iterations."},
                {"title": "While", "description": "Repeat while a condition holds."},
            ]},
            {"title": "Lists", "description": "Ordered collections", "topics": [
                {"title": "Indexes", "description": "Select an element."},
            ]},
        ])

    def test_missing_only_and_scoped_approval(self):
        for url in (self.outlines, reverse("courses:document_detail", args=[self.doc.pk])):
            self.assertContains(self.client.get(url), "Create Content from Outline")
        existing = self.course.lectures.create(number=5, title="LOOPS", description="Teacher notes")
        old = existing.topics.create(title="FOR", sequence=4, description="My example")
        result = self.client.post(self.generate)
        self.assertEqual(result.url, self.detail + f"#review-{self.doc.pk}")
        self.assertIn("course outline", self.parse.call_args.kwargs["instructions"])
        self.assertIn("First section", self.parse.call_args.kwargs["input"])
        self.assertEqual(self.course.lectures.count(), 2)
        self.assertEqual(existing.topics.count(), 2)
        added = self.course.lectures.get(number=6)
        topic = existing.topics.get(sequence=5)
        self.assertEqual(topic.description, "Repeat while a condition holds.")
        self.assertFalse(added.is_verified or topic.is_verified)
        self.assertEqual(added.description, "Ordered collections")
        review = self.client.get(self.detail)
        self.assertContains(review, "Approve outline content")
        self.assertContains(review, 'name="reviewed" value="yes" required')
        self.assertContains(review, topic.description, count=2)
        self.assertContains(review, f'href="#topic-{topic.pk}"')
        self.assertNotContains(review, f'href="#topic-{old.pk}"')
        self.assertContains(self.client.get(self.outlines), "Review generated content")
        self.client.post(self.generate)
        self.parse.assert_called_once()
        self.client.post(self.approve, {"job": "wrong"})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.NEEDS_REVIEW)
        job = self.doc.processing_jobs.get()
        self.client.post(self.approve, {"job": job.pk})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.NEEDS_REVIEW)
        self.client.post(self.approve, {"job": job.pk, "reviewed": "yes"})
        for obj in (self.doc, topic, added, existing, old):
            obj.refresh_from_db()
        self.assertTrue(added.is_verified and topic.is_verified)
        self.assertFalse(existing.is_verified or old.is_verified)
        self.assertEqual(existing.description, "Teacher notes")
        self.assertEqual(old.description, "My example")
        self.assertEqual(self.doc.approved_by, self.teacher)
        self.assertContains(self.client.post(self.generate, follow=True), "No changes made")
        self.parse.assert_called_once()
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.READY)
        self.assertEqual(self.course.lectures.count(), 2)

    def test_topic_only_changes_and_repeat_review(self):
        self.client.post(self.generate)
        first = self.doc.processing_jobs.get()
        self.client.post(self.approve, {"job": first.pk, "reviewed": "yes"})
        self.course.lectures.get(title="Loops").topics.get(title="While").delete()
        self.client.post(self.generate)
        second = self.doc.processing_jobs.order_by("-pk").first()
        self.parse.assert_called_once()
        self.assertEqual(second.processing_report["source_job_id"], first.pk)
        self.assertNotIn("draft", second.processing_report)
        self.assertEqual(second.processing_report["lecture_ids"], [])
        self.assertEqual(len(second.processing_report["topic_ids"]), 1)
        self.assertContains(self.client.get(self.detail), "Approve outline content", count=1)
        self.client.post(self.approve, {"job": first.pk, "reviewed": "yes"})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.NEEDS_REVIEW)
        self.client.post(self.approve, {"job": second.pk, "reviewed": "yes"})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.READY)

    def test_changed_course_title_requires_fresh_draft(self):
        self.client.post(self.generate)
        job = self.doc.processing_jobs.get()
        self.client.post(self.approve, {"job": job.pk, "reviewed": "yes"})
        self.course.title = "Programming"
        self.course.save()
        self.client.post(self.generate)
        self.assertEqual(self.parse.call_count, 2)
        self.assertIn("Course: Programming", self.parse.call_args.kwargs["input"])

    @override_settings(HANDOUT_QUEUE=True)
    def test_queued_generation_and_failure_retry(self):
        self.client.post(self.generate)
        self.client.post(self.generate)
        self.parse.assert_not_called()
        self.assertEqual(self.doc.processing_jobs.count(), 1)
        self.parse.side_effect = OpenAIError("unavailable")
        call_command("process_handouts", once=True)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.FAILED)
        self.assertFalse(self.course.lectures.exists())
        self.parse.side_effect = None
        self.client.post(self.generate)
        call_command("process_handouts", once=True)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(self.course.lectures.count(), 2)

    def test_permissions_and_document_type(self):
        self.assertEqual(self.client.get(self.generate).status_code, 405)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.teacher)
        self.assertEqual(client.post(self.generate).status_code, 403)
        self.client.force_login(make_account("stranger", Role.TEACHER))
        self.assertEqual(self.client.post(self.generate).status_code, 404)
        self.client.force_login(make_account("student", Role.STUDENT))
        self.assertEqual(self.client.post(self.generate).status_code, 403)
        self.client.force_login(self.teacher)
        self.client.post(reverse("courses:document_archive", args=[self.doc.pk]))
        self.client.post(self.generate)
        self.doc.document_type = Document.DocumentType.HANDOUT
        self.doc.save()
        self.assertEqual(self.client.post(self.generate).status_code, 404)
        self.parse.assert_not_called()
        self.assertFalse(self.doc.processing_jobs.exists())

    def test_ambiguous_titles_roll_back_changes(self):
        for number in (1, 2):
            self.course.lectures.create(title="Lists", number=number)
        self.assertContains(self.client.post(self.generate, follow=True), "Multiple lectures match")
        self.assertFalse(self.course.lectures.filter(title="Loops").exists())
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.FAILED)
