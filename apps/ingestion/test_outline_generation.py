from unittest.mock import Mock, patch

import pymupdf
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from openai import OpenAIError

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from .services.handouts import Outline
from .test_handouts import handout


def numbered_pdf(omit=None):
    with pymupdf.open() as pdf:
        for start, end in ((1, 23), (24, 45)):
            lines = [f"45 lectures  |  C and C++    Lectures {start}-{end}", "Lecture No.   Lecture title   Start page"]
            for number in range(start, end + 1):
                if number != omit:
                    title = "Review" if number in (44, 45) else f"Section {number}"
                    lines.append(f"{number}     {title}      {number * 10}")
            pdf.new_page().insert_text((40, 40), "\n".join(lines))
        return SimpleUploadedFile("outline.pdf", pdf.tobytes(), "application/pdf")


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

    @override_settings(OPENAI_API_KEY="")
    def test_numbered_upload_and_delete_before_approval(self):
        response = self.client.post(self.outlines, {"file": numbered_pdf()}, follow=True)
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        self.assertContains(response, "Approve outline content")
        self.assertEqual(doc.status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(len(doc.processing_jobs.get().processing_report["lecture_ids"]), 45)
        lectures = self.course.lectures.order_by("number")
        self.assertEqual(list(lectures.values_list("number", flat=True)), list(range(1, 46)))
        self.assertFalse(lectures.filter(is_verified=True).exists())
        self.assertIn("230–239", lectures.get(number=23).description)
        last = lectures.get(number=45)
        self.assertEqual(last.title, "Review")
        self.assertTrue(last.topics.get().description)
        self.assertContains(response, f'href="?page=5#lecture-{last.pk}"')
        self.parse.assert_not_called()

        confirm = reverse("courses:document_confirm_delete", args=[doc.pk])
        self.assertContains(self.client.get(confirm), "Archive and continue")
        archived = self.client.post(reverse("courses:document_archive", args=[doc.pk]), {"continue": "delete"}, follow=True)
        self.assertContains(archived, "Delete permanently")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("courses:document_delete", args=[doc.pk]), {"confirm": "delete"})
        self.assertFalse(Document.objects.filter(pk=doc.pk).exists())
        self.assertFalse(doc.file.storage.exists(doc.file.name))
        self.assertEqual(lectures.count(), 45)

    def test_numbered_material_upload_preserves_teacher_content_and_approval_scope(self):
        existing = self.course.lectures.create(number=3, title="SECTION 3", description="My notes")
        self.client.post(reverse("courses:material_upload"), {
            "course": self.course.pk, "document_type": "outline", "file": numbered_pdf(),
        })
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        job = doc.processing_jobs.get()
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]),
                         {"job": job.pk, "reviewed": "yes"})
        self.assertEqual(self.course.lectures.filter(is_verified=True, topics__is_verified=True).count(), 44)
        existing.refresh_from_db()
        self.assertFalse(existing.is_verified)
        self.assertEqual(existing.description, "My notes")
        self.assertFalse(existing.topics.exists())
        self.parse.assert_not_called()

    def test_incomplete_table_does_not_create_partial_review(self):
        result = self.client.post(self.outlines, {"file": numbered_pdf(omit=24)}, follow=True)
        self.assertContains(result, "Read 44 of 45")
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        self.assertEqual(doc.status, Document.Status.UPLOADED)
        self.client.post(reverse("courses:create_outline_content", args=[doc.pk]))
        self.parse.assert_not_called()
        self.assertFalse(self.course.lectures.exists())

    @override_settings(AI_MAX_BATCHES=6)
    def test_short_ai_result_does_not_replace_numbered_draft(self):
        self.client.post(self.outlines, {"file": numbered_pdf()})
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        job = doc.processing_jobs.get()
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]),
                         {"job": job.pk, "reviewed": "yes"})
        generate = reverse("courses:create_outline_content", args=[doc.pk])
        def respond(**kwargs):
            if "lecture_9" in kwargs["text_format"].model_fields:
                return Mock(status="incomplete")
            return self.numbered_response(kwargs, range(1, 9))

        self.parse.side_effect = respond
        self.assertContains(self.client.post(generate, follow=True), "Notes for lectures 9–16 were incomplete")
        self.assertEqual(self.parse.call_count, 2)
        self.assertEqual(self.course.lectures.count(), 45)
        self.assertFalse(self.course.lectures.filter(topics__title="Example").exists())

    @staticmethod
    def numbered_response(kwargs, numbers):
        payload = {
            f"lecture_{number}": {
                "description": "Overview",
                "topics": [{"title": "Example", "description": f"Notes for {number}"}],
            }
            for number in reversed(numbers)
        }
        return Mock(status="completed", output_parsed=kwargs["text_format"].model_validate(payload))

    def test_generate_from_pending_local_review_preserves_edits_and_approval_scope(self):
        self.client.post(self.outlines, {"file": numbered_pdf()})
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        local = doc.processing_jobs.get()
        generate = reverse("courses:create_outline_content", args=[doc.pk])
        for url in (self.outlines, self.detail, reverse("courses:document_detail", args=[doc.pk])):
            self.assertContains(self.client.get(url), f'action="{generate}"')
        first = self.course.lectures.get(number=1)
        first.description = "Teacher overview"
        first.save()
        prompt = first.topics.get()
        prompt.description = "Teacher exercise"
        prompt.save()
        self.parse.side_effect = self.respond_to_numbered_batch
        response = self.client.post(generate, follow=True)
        self.assertContains(response, "OpenAI notes ready for review")
        self.assertEqual(self.parse.call_count, 6)
        job = doc.processing_jobs.order_by("-pk").first()
        self.assertEqual(job.processing_report["local_review_id"], local.pk)
        self.assertEqual(job.processing_report["lecture_ids"], local.processing_report["lecture_ids"])
        self.assertEqual(len(job.processing_report["topic_ids"]), 46)
        first.refresh_from_db()
        prompt.refresh_from_db()
        self.assertEqual(first.description, "Teacher overview")
        self.assertEqual(prompt.description, "Teacher exercise")
        self.assertEqual(self.course.lectures.filter(description="Overview").count(), 44)
        self.assertEqual(self.course.lectures.filter(topics__discovery_source="llm").count(), 45)
        self.client.post(generate)
        self.assertEqual(self.parse.call_count, 6)
        approve = reverse("courses:approve_handout", args=[self.course.pk, doc.pk])
        self.client.post(approve, {"job": local.pk, "reviewed": "yes"})
        self.assertFalse(self.course.lectures.filter(is_verified=True).exists())
        self.client.post(approve, {"job": job.pk, "reviewed": "yes"})
        self.assertEqual(self.course.lectures.filter(is_verified=True).count(), 45)
        self.assertFalse(self.course.lectures.filter(topics__is_verified=False).exists())

    def test_upload_and_generate_with_openai(self):
        self.assertContains(self.client.get(self.outlines), "Upload and generate with OpenAI")
        self.parse.side_effect = self.respond_to_numbered_batch
        result = self.client.post(self.outlines, {"file": numbered_pdf(), "generate": "yes"}, follow=True)
        self.assertContains(result, "OpenAI notes ready for review")
        self.assertEqual(self.course.lectures.filter(description="Overview", topics__title="Example").count(), 45)
        self.assertFalse(self.course.lectures.filter(topics__title="Study prompt").exists())
        self.assertContains(self.client.get(self.outlines), "Review generated content")

    @override_settings(HANDOUT_QUEUE=True)
    def test_failed_enrichment_retains_draft_and_retry_action(self):
        self.client.post(self.outlines, {"file": numbered_pdf(), "generate": "yes"})
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        self.assertEqual(doc.status, Document.Status.PROCESSING)
        self.parse.side_effect = OpenAIError("unavailable")
        call_command("process_handouts", once=True)
        doc.refresh_from_db()
        self.assertEqual(doc.status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(self.course.lectures.filter(topics__title="Study prompt").count(), 45)
        generate = reverse("courses:create_outline_content", args=[doc.pk])
        self.assertContains(self.client.get(self.outlines), f'action="{generate}"')
        self.parse.side_effect = self.respond_to_numbered_batch
        self.client.post(generate)
        call_command("process_handouts", once=True)
        self.assertEqual(self.course.lectures.filter(description="Overview").count(), 45)

    def respond_to_numbered_batch(self, **kwargs):
        numbers = [int(line.split(":")[0].split("_")[1]) for line in kwargs["input"].splitlines()[1:]]
        return self.numbered_response(kwargs, numbers)

    def test_numbered_ai_batches_preserve_order_and_reuse_complete_draft(self):
        self.client.post(self.outlines, {"file": numbered_pdf()})
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        approve = reverse("courses:approve_handout", args=[self.course.pk, doc.pk])
        generate = reverse("courses:create_outline_content", args=[doc.pk])
        self.client.post(approve, {"job": doc.processing_jobs.get().pk, "reviewed": "yes"})

        self.parse.side_effect = self.respond_to_numbered_batch
        self.client.post(generate)
        self.assertEqual(self.parse.call_count, 6)
        job = doc.processing_jobs.order_by("-pk").first()
        self.assertEqual(job.processing_report["lecture_ids"], [])
        self.assertEqual(len(job.processing_report["topic_ids"]), 45)
        self.assertEqual(self.course.lectures.get(number=45).topics.get(title="Example").description, "Notes for 45")
        self.client.post(approve, {"job": job.pk, "reviewed": "yes"})
        self.assertContains(self.client.post(generate, follow=True), "No changes made")
        self.assertEqual(self.parse.call_count, 6)

    def test_interrupted_second_batch_recovers_without_repeating_first(self):
        self.client.post(self.outlines, {"file": numbered_pdf()})
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        approve = reverse("courses:approve_handout", args=[self.course.pk, doc.pk])
        self.client.post(approve, {"job": doc.processing_jobs.get().pk, "reviewed": "yes"})
        batches = []

        def respond(**kwargs):
            numbers = [int(key.removeprefix("lecture_")) for key in kwargs["text_format"].model_fields]
            batches.append(numbers)
            if numbers == list(range(9, 17)):
                # Simulate a response that omitted a required row.
                return self.numbered_response(kwargs, numbers[:-1])
            return self.numbered_response(kwargs, numbers)

        self.parse.side_effect = respond
        self.client.post(reverse("courses:create_outline_content", args=[doc.pk]))
        self.assertEqual(batches[:4], [list(range(1, 9)), list(range(9, 17)), [9, 10, 11, 12], [13, 14, 15, 16]])
        self.assertEqual(len(batches), 8)
        doc.refresh_from_db()
        self.assertEqual(doc.status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(list(self.course.lectures.filter(topics__title="Example").order_by("number")
                              .values_list("topics__description", flat=True)), [f"Notes for {n}" for n in range(1, 46)])

    def test_number_conflict_keeps_pdf_and_rolls_back_draft(self):
        self.course.lectures.create(number=44, title="Teacher lecture")
        result = self.client.post(self.outlines, {"file": numbered_pdf()}, follow=True)
        self.assertContains(result, "Lecture 44 already has a different title")
        doc = self.course.documents.exclude(pk=self.doc.pk).get()
        self.assertFalse(doc.processing_jobs.exists())
        self.assertEqual(doc.status, Document.Status.UPLOADED)
        self.assertEqual(self.course.lectures.get().title, "Teacher lecture")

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
