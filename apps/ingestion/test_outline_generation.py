import json
from io import BytesIO
from unittest.mock import AsyncMock, Mock, patch

import pymupdf
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from openai import OpenAIError
from pptx import Presentation

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document, LecturePresentation
from apps.ingestion.models import DocumentPage, PageSegment, MappingRevision
from .services.handouts import MergedLesson, Outline
from .test_handouts import handout, merged_response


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
        client = self.enterContext(patch("apps.ingestion.services.handouts.AsyncOpenAI"))
        self.parse = AsyncMock()
        client.return_value.__aenter__.return_value.responses.parse = self.parse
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

    def test_retry_mixed_topic_and_save_only_english(self):
        english = self.parse.return_value.output_parsed
        mixed = english.model_copy(deep=True)
        mixed.lectures[1].topics[0].description = "Indexing. এটি একটি উদাহরণ।"
        self.parse.side_effect = [
            Mock(status="completed", output_parsed=mixed),
            Mock(status="completed", output_parsed=english),
        ]
        self.client.post(self.generate)
        self.assertEqual(self.parse.call_count, 2)
        self.assertIn("entirely in English", self.parse.call_args.kwargs["instructions"])
        self.assertEqual(self.course.lectures.get(number=2).topics.get().description, "Select an element.")

    def test_two_mixed_language_responses_leave_no_partial_lectures(self):
        self.parse.return_value.output_parsed.lectures[1].title = "Lists और Arrays"
        self.assertContains(self.client.post(self.generate, follow=True), "Non-English content")
        self.assertEqual(self.parse.call_count, 2)
        self.assertFalse(self.course.lectures.exists())
        self.assertNotIn("draft", self.doc.processing_jobs.get().processing_report)

    def test_mixed_language_cache_is_regenerated(self):
        self.client.post(self.generate)
        job = self.doc.processing_jobs.get()
        self.client.post(self.approve, {"job": job.pk, "reviewed": "yes"})
        job.processing_report["draft"]["lectures"][0]["description"] = "উদাহরণ"
        job.save(update_fields=["processing_report"])
        self.client.post(self.generate)
        self.assertEqual(self.parse.call_count, 2)
        self.assertNotIn("source_job_id", self.doc.processing_jobs.latest("pk").processing_report)

    def test_legacy_non_english_topic_blocks_whole_approval(self):
        self.client.post(self.generate)
        job = self.doc.processing_jobs.get()
        self.course.lectures.get(number=2).topics.update(description="यह एक उदाहरण है।")
        result = self.client.post(self.approve, {"job": job.pk, "reviewed": "yes"}, follow=True)
        self.assertContains(result, "Edit the non-English")
        self.assertFalse(self.course.lectures.filter(is_verified=True).exists())
        self.assertFalse(self.course.lectures.filter(topics__is_verified=True).exists())
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.NEEDS_REVIEW)

    @patch("apps.ingestion.services.handouts.read_pages")
    def test_translates_only_non_english_table_heading(self, read):
        read.return_value = ("2 lectures\nLecture No. Lecture title Start page\n1 Loops 3\n2 सूची 7", [])

        def translated_batch(**kwargs):
            content = {"description": "An overview", "topics": [{"title": "Example", "description": "Use a list."}]}
            batch = kwargs["text_format"].model_validate({
                "lecture_1": content, "lecture_2": {**content, "english_title": "Lists"},
            })
            return Mock(status="completed", output_parsed=batch)

        self.parse.side_effect = translated_batch
        self.client.post(self.generate)
        self.assertEqual(list(self.course.lectures.values_list("title", flat=True)), ["Loops", "Lists"])

    def test_first_outline_and_scoped_approval(self):
        for url in (self.outlines, reverse("courses:document_detail", args=[self.doc.pk])):
            self.assertContains(self.client.get(url), "Create Content from Outline")
        result = self.client.post(self.generate)
        self.assertEqual(result.url, self.detail + f"#review-{self.doc.pk}")
        self.assertIn("course outline", self.parse.call_args.kwargs["instructions"])
        self.assertIn("First section", self.parse.call_args.kwargs["input"])
        self.assertEqual(self.course.lectures.count(), 2)
        added = self.course.lectures.get(title="Loops")
        topic = added.topics.get(title="While")
        old = added.topics.create(title="Extra notes", sequence=4, description="My example")
        self.assertFalse(added.is_verified or topic.is_verified)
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
        for obj in (self.doc, topic, added, old):
            obj.refresh_from_db()
        self.assertTrue(added.is_verified and topic.is_verified)
        self.assertFalse(old.is_verified)
        self.assertEqual(old.description, "My example")
        self.assertEqual(self.doc.approved_by, self.teacher)
        self.assertContains(self.client.post(self.generate, follow=True), "No changes made")
        self.parse.assert_called_once()
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.READY)
        self.assertEqual(self.course.lectures.count(), 2)

    def test_new_outline_reorders_merges_and_preserves_content_on_approval(self):
        lists = self.course.lectures.create(number=1, title="Lists", description="Teacher lists")
        loops = self.course.lectures.create(number=2, title="Loops", description="Teacher loops")
        extra = self.course.lectures.create(number=3, title="Loops", description="Other example")
        first = loops.topics.create(title="For", description="Counting")
        other = extra.topics.create(title="FOR", description="Stepping")
        moved = extra.topics.create(title="Indexes", description="Teacher indexing", sequence=2)
        slides = self.course.documents.create(
            document_type="pptx", uploaded_by=self.teacher, file="slides.pptx", file_hash="c"*64,
            original_filename="slides.pptx", file_size=100, total_pages=1,
        )
        presentation = LecturePresentation.objects.create(document=slides, lecture=extra)
        page = DocumentPage.objects.create(document=self.doc, physical_page_number=1)
        segment = PageSegment.objects.create(page=page, sequence=1, content="For", lecture=extra, topic=other)
        revision = MappingRevision.objects.create(segment=segment, change_reason="Verified")
        self.parse.return_value.output_parsed.lectures.extend(Outline(lectures=[
            {"title": "Files", "description": "Storage", "topics": [{"title": "Read", "description": "Open"}]},
            {"title": "Functions", "description": "Calls", "topics": [{"title": "Return", "description": "Exit"}]},
        ]).lectures)
        response = self.client.post(self.generate, follow=True)
        self.assertNotIn("Existing lectures and topics", self.parse.call_args.kwargs["input"])
        self.assertContains(response, "Review 4 outline lectures")
        self.assertContains(response, "Teacher indexing")
        self.assertEqual(self.course.lectures.count(), 3)
        job = self.doc.processing_jobs.get()
        self.client.post(self.approve, {"job": job.pk, "reviewed": "yes"})
        self.assertEqual(list(self.course.lectures.values_list("number", "title")),
                         [(1, "Loops"), (2, "Lists"), (3, "Files"), (4, "Functions")])
        for item in (loops, lists, first, moved, presentation, segment, revision):
            item.refresh_from_db()
        self.assertIn("Other example", loops.description)
        self.assertIn("Teacher loops", loops.description)
        self.assertIn("Teacher lists", lists.description)
        self.assertIn("Counting", first.description)
        self.assertIn("Stepping", first.description)
        self.assertEqual(moved.lecture, lists)
        self.assertEqual(segment.topic, first)
        self.assertEqual(segment.lecture, loops)
        self.assertEqual(presentation.lecture, loops)
        self.assertEqual(self.course.lectures.filter(from_outline=True).count(), 4)

    def test_stale_outline_does_not_overwrite_edits(self):
        lecture = self.course.lectures.create(number=3, title="Loops")
        self.client.post(self.generate)
        job = self.doc.processing_jobs.get()
        lecture.description = "Teacher edit"
        lecture.save()
        response = self.client.post(self.approve, {"job": job.pk, "reviewed": "yes"}, follow=True)
        self.assertContains(response, "course changed during review")
        self.assertEqual(self.course.lectures.get().description, "Teacher edit")
        self.client.post(self.approve, {"job": job.pk, "discard": "yes"})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.UPLOADED)

    def generate_notes(self, **kwargs):
        headings = json.loads(kwargs["input"])["lectures"]
        schema = kwargs["text_format"]
        self.assertEqual(set(schema.model_json_schema()["required"]), set(headings))
        return Mock(status="completed", output_parsed=schema.model_validate({
            key: {"description": f"Notes for {key}", "topics": [{"title": "Topic", "description": title}]}
            for key, title in reversed(headings.items())
        }))

    @patch("apps.ingestion.services.handouts.read_pages")
    def test_complete_numbered_outline_in_batches(self, read):
        self.course.lectures.create(number=1, title="Unit 2")
        self.course.lectures.create(number=2, title="Unit 1")
        self.course.lectures.create(number=3, title="Unit 4")
        read.return_value = ("45 lectures\nLecture No.  Lecture title  Start page\n" + "\n".join(
            f"{n}  Unit {n}  {n*2}" for n in range(1,46)), [])
        self.parse.side_effect = self.generate_notes
        self.assertContains(self.client.post(self.generate, follow=True), "Review 45 outline lectures")
        self.assertEqual(self.parse.call_count, 8)
        self.assertEqual(self.course.lectures.count(), 3)
        self.client.post(self.approve, {"job": self.doc.processing_jobs.get().pk, "reviewed": "yes"})
        self.assertEqual(list(self.course.lectures.values_list("title", flat=True)), [f"Unit {i}" for i in range(1,46)])
        for number in (7, 45):
            lecture = self.course.lectures.get(number=number)
            self.assertEqual(lecture.description, f"Notes for lecture_{number}")
            self.assertEqual(lecture.topics.get().description, lecture.title)

    @patch("apps.ingestion.services.handouts.read_pages")
    def test_repeated_heading_keeps_both_numbered_rows(self, read):
        read.return_value = ("2 lectures\nLecture No. Lecture title Start page\n1 C++: Arrays 3\n2 C++: Arrays 7", [])
        self.parse.side_effect = self.generate_notes
        self.client.post(self.generate)
        self.assertEqual(list(self.course.lectures.values_list("number", "title", "description")), [
            (1, "C++: Arrays", "Notes for lecture_1"), (2, "C++: Arrays", "Notes for lecture_2"),
        ])

    @patch("apps.ingestion.services.handouts.read_pages")
    def test_incomplete_last_batch_does_not_save_first_batch(self, read):
        read.return_value = ("7 lectures\nLecture No. Lecture title Start page\n" + "\n".join(
            f"{n} Unit {n} {n*2}" for n in range(1, 8)), [])

        def partial(**kwargs):
            if "lecture_7" in kwargs["text_format"].model_fields:
                return Mock(status="incomplete", output_parsed=None)
            return self.generate_notes(**kwargs)

        self.parse.side_effect = partial
        self.client.post(self.generate)
        self.doc.refresh_from_db()
        self.assertEqual(self.parse.call_count, 2)
        self.assertEqual(self.doc.status, Document.Status.FAILED)
        self.assertFalse(self.course.lectures.exists())

    @patch("apps.ingestion.services.handouts.read_pages")
    def test_incomplete_table_leaves_course_intact(self, read):
        original = self.course.lectures.create(number=1, title="Teacher lecture")
        read.return_value = ("3 lectures\nLecture No. Lecture title Start page\n1 Loops 3\n3 Lists 13", [])
        response = self.client.post(self.generate, follow=True)
        self.assertContains(response, "inconsistent lecture numbers")
        self.parse.assert_not_called()
        self.assertEqual(self.course.lectures.get(), original)

    def test_topic_only_changes_and_repeat_review(self):
        self.parse.side_effect = merged_response
        self.client.post(self.generate)
        first = self.doc.processing_jobs.get()
        self.client.post(self.approve, {"job": first.pk, "reviewed": "yes"})
        self.course.lectures.get(title="Loops").topics.get(title="While").delete()
        self.client.post(self.generate)
        second = self.doc.processing_jobs.order_by("-pk").first()
        self.assertEqual(self.parse.call_count, 2)
        self.assertEqual(second.processing_report["source_job_id"], first.pk)
        self.assertNotIn("draft", second.processing_report)
        self.assertEqual(second.processing_report["lecture_ids"], [])
        self.assertIn("Repeat while a condition holds.", second.processing_report["proposals"][0]["notes"])
        self.assertContains(self.client.get(self.detail), "Approve merged lecture", count=1)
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

    def test_ambiguous_titles_use_content_similarity(self):
        for number in (1, 2):
            self.course.lectures.create(title="Lists", number=number)
        self.assertNotContains(self.client.post(self.generate, follow=True), "Select an existing lecture")
        self.assertFalse(self.course.lectures.filter(title="Loops").exists())
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, Document.Status.NEEDS_REVIEW)

    def prepare_enrichment(self):
        self.client.post(self.generate)
        self.assertEqual(self.course.lectures.filter(from_outline=True).count(), 2)
        self.client.post(self.approve, {"job": self.doc.processing_jobs.get().pk, "reviewed": "yes"})
        self.parse.return_value.output_parsed = Outline(lectures=[
            {"title": "LOOPS", "description": "A loop repeats instructions.", "topics": [
                {"title": "for", "description": "For example, count from one to five."},
                {"title": "Break", "description": "Exit the loop early."},
            ]},
            {"title": "[Unmatched]", "description": "Ordered collections", "topics": [
                {"title": "Slicing", "description": "Select elements in lists."},
            ]},
        ])
        self.upload = reverse("courses:upload_handout", args=[self.course.pk])
        self.parse.side_effect = merged_response
        return self.course.lectures.get(title="Loops")

    def test_handout_enriches_only_after_approval(self):
        lecture = self.prepare_enrichment()
        response = self.client.post(self.upload, {"handout": handout()}, follow=True)
        self.assertContains(response, "Approve merged lectures")
        self.assertContains(response, "Slicing")
        self.assertIn("Loops", self.parse.call_args_list[1].kwargs["input"])
        self.assertEqual(self.course.lectures.count(), 2)
        self.assertEqual(lecture.topics.count(), 2)
        doc = self.course.documents.get(document_type="handout")
        approve = reverse("courses:approve_handout", args=[self.course.pk, doc.pk])
        job = doc.processing_jobs.get()
        self.client.post(approve, {"job": job.pk})
        lecture.refresh_from_db()
        self.assertEqual(lecture.description, "Iteration")
        self.client.post(approve, {"job": job.pk, "reviewed": "yes"})
        lecture.refresh_from_db()
        self.assertIn("Exit the loop early.", lecture.description)
        self.assertNotIn("Slicing", lecture.description)
        self.assertEqual(lecture.topics.get(title="For").description, "Count iterations.")
        self.assertIn("Slicing", self.course.lectures.get(title="Lists").description)
        self.assertNotContains(self.client.get(self.detail), "<h6>Topics</h6>")
        self.assertEqual(self.course.lectures.count(), 2)
        self.assertEqual(lecture.topics.count(), 2)
        doc.refresh_from_db()
        self.assertEqual(doc.status, Document.Status.READY)

    def test_queued_private_pdf_can_be_discarded(self):
        lecture = self.prepare_enrichment()
        self.client.post(reverse("courses:material_upload"), {
            "course": self.course.pk, "document_type": "lecture", "file": handout(),
        })
        doc = self.course.documents.get(document_type="lecture")
        self.parse.assert_called_once()
        url = reverse("courses:enrich_lectures", args=[doc.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(make_account("other_teacher", Role.TEACHER))
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.teacher)
        with override_settings(HANDOUT_QUEUE=True):
            self.client.post(url)
            call_command("process_handouts", once=True)
        self.assertContains(self.client.get(self.detail), "Approve merged lectures")
        approve = reverse("courses:approve_handout", args=[self.course.pk, doc.pk])
        self.client.post(approve, {"job": doc.processing_jobs.get().pk, "discard": "yes"})
        self.assertNotContains(self.client.get(self.detail), "Approve merged lectures")
        lecture.refresh_from_db()
        self.assertEqual(lecture.description, "Iteration")
        self.assertEqual(lecture.topics.count(), 2)
        self.assertEqual(self.course.lectures.count(), 2)

    def test_presentation_prefers_selected_lecture_and_can_cover_other_lectures(self):
        lecture = self.prepare_enrichment()
        slides = Presentation()
        slide = slides.slides.add_slide(slides.slide_layouts[0])
        slide.shapes.title.text = "For loop example"
        data = BytesIO()
        slides.save(data)
        url = reverse("courses:pptx_upload")
        for number in (99, lecture.number):
            response = self.client.post(url, {
                "course": self.course.pk, "lecture_number": number, "confirm_create_lecture": "on",
                "lecture_title": "Extra", "presentation": SimpleUploadedFile("loops.pptx", data.getvalue()),
            })
            if number == 99:
                self.assertIn("lecture_number", response.context["form"].errors)
        doc = self.course.documents.get(document_type="pptx")
        self.assertContains(self.client.get(response.url), "Improve existing lectures")
        self.client.post(reverse("courses:enrich_lectures", args=[doc.pk]))
        prompt = self.parse.call_args_list[1].kwargs["input"]
        self.assertIn("For loop example", prompt)
        self.assertIn("Lists", prompt)
        self.assertIn(f"Primary lecture: {lecture.number}", prompt)
        self.assertContains(self.client.get(self.detail), "Approve merged lectures")
        self.assertEqual(self.course.lectures.count(), 2)

    def merge_slides(self, *, incomplete=False):
        lecture = self.prepare_enrichment()
        self.parse.side_effect = None
        deck = Presentation()
        deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Counting from one to five"
        data = BytesIO()
        deck.save(data)
        self.parse.return_value.output_parsed = MergedLesson(
            overview="Iteration repeats a set of instructions.",
            objectives=["Explain repetition."],
            sections=[{"title": "Counting", "description": "Use a loop to count from one to five."}],
            worked_example="Print each number in order.",
            takeaways=["The counter changes after each step."],
            review_questions=["How many times will the loop run?"],
        )
        if incomplete:
            self.parse.return_value.status = "incomplete"
        response = self.client.post(reverse("courses:pptx_upload"), {
            "course": self.course.pk, "lecture_number": lecture.number, "merge": "yes",
            "presentation": SimpleUploadedFile("loops.pptx", data.getvalue()),
        }, follow=True)
        return lecture, self.course.documents.get(document_type="pptx"), response

    def test_merge_rewrites_only_selected_lecture_after_review(self):
        lecture, doc, response = self.merge_slides()
        self.assertContains(response, "Approve merged lecture")
        self.assertContains(response, "Count iterations.")
        self.assertContains(response, "Counting from one to five")
        payload = json.loads(self.parse.call_args.kwargs["input"])
        self.assertIn("Counting from one to five", payload["slides"])
        self.assertEqual(payload["lecture"]["notes"], lecture.description)
        self.assertEqual(len(payload["lecture"]["topics"]), 2)
        lecture.refresh_from_db()
        self.assertEqual(lecture.description, "Iteration")
        response = self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]),
                                    {"job": doc.processing_jobs.get().pk, "reviewed": "yes"}, follow=True)
        self.assertContains(response, '<h4 class="h5 fw-bold">Worked example</h4>', html=True)
        self.assertContains(response, "<li>Explain repetition.</li>", html=True)
        self.assertContains(response, "Lecture sources")
        self.assertContains(response, "How many times will the loop run?", count=1)
        self.assertNotContains(response, "Count iterations.")
        self.assertNotContains(response, "Counting from one to five")
        self.assertContains(response, reverse("courses:document_detail", args=[doc.pk]))
        topic = lecture.topics.get(title="For")
        self.assertContains(response, reverse("courses:topic_edit", args=[self.course.pk, lecture.pk, topic.pk]))
        topic.description = "An additional teacher example."
        topic.save()
        updated = self.client.get(self.detail)
        self.assertContains(updated, topic.description, count=1)
        self.assertNotContains(updated, "Repeat while a condition holds.")
        lecture.refresh_from_db()
        self.assertTrue(lecture.description.startswith("## Overview"))
        self.assertEqual(lecture.topics.count(), 2)
        self.assertEqual(self.course.lectures.get(title="Lists").description, "Ordered collections")

    def test_handout_after_slides_integrates_both_topics_in_one_revision(self):
        lecture, deck, _ = self.merge_slides()
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, deck.pk]),
                         {"job": deck.processing_jobs.get().pk, "reviewed": "yes"})
        lecture.refresh_from_db()
        self.parse.reset_mock()
        self.parse.side_effect = merged_response
        self.parse.return_value.output_parsed = Outline(lectures=[
            {"title": "Loops", "description": "Counting", "topics": [
                {"title": "For", "description": "Count from zero to four."},
            ]},
            {"title": "Lecture 1: Loops", "description": "Conditions", "topics": [
                {"title": "While", "description": "Test the condition before each step."},
            ]},
        ])
        self.client.post(self.upload, {"handout": handout()})
        self.assertEqual(self.parse.call_count, 2)
        payload = json.loads(self.parse.call_args.kwargs["input"])
        self.assertEqual(payload["lecture"]["notes"], lecture.description)
        self.assertEqual(len(payload["material"]["topics"]), 2)
        doc = self.course.documents.get(document_type="handout")
        response = self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]),
                                    {"job": doc.processing_jobs.get().pk, "reviewed": "yes"}, follow=True)
        lesson = response.context["lectures"][0]
        self.assertEqual(lesson.visible_topics, [])
        self.assertEqual(len(lesson.merged_topics), 2)
        self.assertEqual(lesson.slide_decks, [])
        self.assertContains(response, reverse("courses:document_detail", args=[deck.pk]))
        self.assertContains(response, "Count from zero to four.", count=1)
        self.assertContains(response, "Test the condition before each step.", count=1)
        self.assertNotContains(response, "Counting from one to five")
        self.assertTrue(lesson.description.endswith("What changes?"))

    def test_incomplete_second_merge_leaves_no_partial_review(self):
        self.prepare_enrichment()

        def incomplete(**kwargs):
            if kwargs["text_format"] is MergedLesson and json.loads(kwargs["input"])["lecture"]["number"] == 2:
                return Mock(status="incomplete", output_parsed=None)
            return merged_response(**kwargs)

        self.parse.side_effect = incomplete
        response = self.client.post(self.upload, {"handout": handout()}, follow=True)
        self.assertContains(response, "merged lecture was incomplete")
        self.assertFalse(self.course.documents.filter(document_type="handout").exists())
        self.assertEqual(self.course.lectures.get(number=1).description, "Iteration")
        self.assertEqual(self.course.lectures.get(number=2).description, "Ordered collections")

    def test_topic_edit_blocks_all_handout_replacements(self):
        lecture = self.prepare_enrichment()
        self.client.post(self.upload, {"handout": handout()})
        doc = self.course.documents.get(document_type="handout")
        other = self.course.lectures.get(title="Lists")
        other.topics.update(description="Teacher correction")
        response = self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]),
                                    {"job": doc.processing_jobs.get().pk, "reviewed": "yes"}, follow=True)
        self.assertContains(response, "changed during review")
        lecture.refresh_from_db()
        self.assertEqual(lecture.description, "Iteration")
        self.assertEqual(other.topics.get().description, "Teacher correction")

    def test_merge_rejects_concurrent_edits(self):
        lecture, doc, _ = self.merge_slides()
        lecture.description = "New teacher notes"
        lecture.save()
        result = self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]),
                                  {"job": doc.processing_jobs.get().pk, "reviewed": "yes"}, follow=True)
        self.assertContains(result, "changed during review")
        lecture.refresh_from_db()
        self.assertEqual(lecture.description, "New teacher notes")

    def test_incomplete_merge_preserves_notes_and_slides(self):
        lecture, doc, result = self.merge_slides(incomplete=True)
        self.assertContains(result, "merged lecture was incomplete")
        lecture.refresh_from_db()
        self.assertEqual(lecture.description, "Iteration")
        self.assertEqual(doc.lecture_presentation.slides.count(), 1)

    def test_unmatched_handout_does_not_create_a_lecture(self):
        self.prepare_enrichment()
        self.parse.return_value.output_parsed.lectures.pop(0)
        response = self.client.post(self.upload, {"handout": handout()}, follow=True)
        self.assertNotContains(response, "Select an existing lecture")
        self.assertContains(response, "Select elements in lists.")
        self.assertEqual(self.course.lectures.count(), 2)
        self.assertTrue(self.course.documents.filter(document_type="handout", status="needs_review").exists())

    def test_empty_model_batch_keeps_source_text_for_automatic_assignment(self):
        lecture = self.prepare_enrichment()
        self.parse.return_value.output_parsed = Outline(lectures=[])
        response = self.client.post(self.upload, {"handout": handout()}, follow=True)
        self.assertContains(response, "First section")
        self.assertContains(response, "Final section")
        doc = self.course.documents.get(document_type="handout")
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]), {
            "job": doc.processing_jobs.get().pk, "reviewed": "yes",
        })
        self.assertTrue(self.course.lectures.filter(description__contains="Final section").exists())
        self.assertEqual(self.course.lectures.count(), 2)

    def test_unmatched_section_splits_topics_by_existing_notes(self):
        self.parse.side_effect = merged_response
        first = self.course.lectures.create(number=1, title="Language", description="Compiler syntax")
        second = self.course.lectures.create(number=2, title="Hardware")
        topic = second.topics.create(title="Operations", description="Bitwise operators shift binary digits.")
        self.parse.return_value.output_parsed = Outline(lectures=[{
            "title": "[Unmatched]", "description": "A mixed checklist",
            "topics": [
                {"title": "Shifting", "description": "Shift binary digits with bitwise operators."},
                {"title": "Translation", "description": "The compiler checks syntax."},
            ],
        }])
        response = self.client.post(reverse("courses:upload_handout", args=[self.course.pk]), {"handout": handout()}, follow=True)
        self.assertNotContains(response, "Select an existing lecture")
        self.assertContains(response, "Matched by content similarity")
        self.assertEqual(first.topics.count(), 0)
        doc = self.course.documents.get(document_type="handout")
        job = doc.processing_jobs.get()
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, doc.pk]), {"job": job.pk, "reviewed": "yes"})
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIn("Translation", first.description)
        self.assertIn("Shifting", second.description)
        self.assertFalse(first.topics.exists())
        self.assertEqual(second.topics.get(), topic)
        self.assertEqual(self.course.lectures.count(), 2)

    def test_powerpoint_automatically_selects_lecture_from_slides(self):
        self.prepare_enrichment()
        slides = Presentation()
        slide = slides.slides.add_slide(slides.slide_layouts[0])
        slide.shapes.title.text = "Lists and indexes"
        data = BytesIO()
        slides.save(data)
        response = self.client.post(reverse("courses:pptx_upload"), {
            "course": self.course.pk, "presentation": SimpleUploadedFile("lists.pptx", data.getvalue()),
        })
        self.assertEqual(response.status_code, 302)
        doc = self.course.documents.get(document_type="pptx")
        self.assertEqual(doc.lecture_presentation.lecture.title, "Lists")
        self.assertEqual(self.course.lectures.count(), 2)

    def test_legacy_review_automatically_matches_and_checks_for_changes(self):
        lecture = self.course.lectures.create(number=1, title="Memory allocation")
        self.course.lectures.create(number=2, title="Streams")
        self.doc.status = Document.Status.NEEDS_REVIEW
        self.doc.processing_version = "enrichment-v1"
        self.doc.save()
        job = self.doc.processing_jobs.create(status="succeeded", processing_report={
            "proposals": [], "unassigned": [{
                "title": "[Unmatched]", "notes": "Allocate memory.",
                "topics": [{"title": "Heap", "notes": "Dynamic memory allocation."}],
            }],
        })
        response = self.client.get(self.detail)
        self.assertNotContains(response, "Select an existing lecture")
        self.assertContains(response, "Dynamic memory allocation.")
        data = {"job": job.pk, "reviewed": "yes", "match_digest": "old"}
        self.client.post(self.approve, data)
        self.assertFalse(lecture.topics.exists())
        data["match_digest"] = response.context["handouts"][0].review_jobs[0].match_digest
        self.client.post(self.approve, data)
        self.assertEqual(lecture.topics.get().title, "Heap")
        self.parse.assert_not_called()
