import json
from unittest.mock import DEFAULT, AsyncMock, Mock, patch

import pymupdf
from django.core.management import call_command
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from openai import OpenAIError, RateLimitError

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from .services.handouts import MergedLesson, Outline


def merged_response(**kwargs):
    if kwargs["text_format"] is not MergedLesson:
        return DEFAULT
    payload = json.loads(kwargs["input"])
    material = payload["material"]
    return Mock(status="completed", output_parsed=MergedLesson(
        overview="Revised " + payload["lecture"]["title"],
        objectives=["Explain the process."],
        sections=[{"title": t["title"], "description": t["notes"]} for t in material["topics"]]
                 or [{"title": "Process", "description": material["notes"]}],
        worked_example="Work through the example.",
        takeaways=["Check each step."],
        review_questions=["What changes?"],
    ))


def handout():
    with pymupdf.open() as pdf:
        for text in ("First section", "Final section"):
            pdf.new_page().insert_text((50, 50), text)
        return SimpleUploadedFile("notes.pdf", pdf.tobytes(), "application/pdf")


@override_settings(OPENAI_API_KEY="test", HANDOUT_QUEUE=False, HANDOUTS_PER_DAY=10, PDF_MAX_PAGES=600, PDF_MAX_CHARS=300000, AI_MAX_BATCHES=10)
class HandoutTests(AccountTestCase):
    def setUp(self):
        teacher = make_account("teacher", Role.TEACHER)
        self.client.force_login(teacher)
        self.course = Course.objects.create(code="CS", title="Computing", created_by=teacher)
        self.url = reverse("courses:upload_handout", args=[self.course.pk])
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", InMemoryStorage()))
        client = self.enterContext(patch("apps.ingestion.services.handouts.AsyncOpenAI"))
        self.client_factory = client
        self.parse = AsyncMock()
        client.return_value.__aenter__.return_value.responses.parse = self.parse
        self.parse.return_value.status = "completed"
        self.parse.return_value.output_parsed = Outline(lectures=[{
            "title": "Loops", "description": "Iteration",
            "topics": [{"title": "For", "description": "Repeat a block."}],
        }])

    @patch("apps.ingestion.services.handouts.BATCH_SIZE", 25)
    def test_all_pages_generate_and_duplicate_reopens_review(self):
        upload = handout()
        response = self.client.post(self.url, {"handout": upload}, follow=True)
        self.assertContains(response, "Ready for review: 1 lecture and 1 topic.")
        inputs = "".join(call.kwargs["input"] for call in self.parse.call_args_list)
        self.assertIn("First section", inputs)
        self.assertIn("Final section", inputs)
        self.assertGreater(self.parse.call_count, 1)
        lecture = self.course.lectures.get(number=1)
        self.assertEqual(lecture.topics.get().title, "For")
        self.assertFalse(lecture.is_verified)
        self.assertEqual(self.course.documents.get().total_pages, 2)
        document = self.course.documents.get()
        upload.seek(0)
        self.parse.reset_mock()
        with self.settings(OPENAI_API_KEY=""):
            repeat = self.client.post(self.url, {"handout": SimpleUploadedFile("renamed.pdf", upload.read())})
        self.assertEqual(repeat.url, reverse("courses:course_detail", args=[self.course.pk]) + f"#review-{document.pk}")
        self.assertEqual(document.processing_jobs.count(), 1)
        self.assertEqual(self.course.lectures.count(), 1)
        self.parse.assert_not_called()

    @override_settings(HANDOUT_QUEUE=True, HANDOUTS_PER_DAY=1)
    def test_repeat_while_queued_and_after_approval_reuses_file_and_job(self):
        data = handout().read()
        def submit():
            return self.client.post(self.url, {"handout": SimpleUploadedFile("copy.pdf", data)})

        submit()
        document = self.course.documents.get()
        url = reverse("courses:document_detail", args=[document.pk])
        self.assertRedirects(submit(), url)
        call_command("process_handouts", once=True)
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, document.pk]))
        self.client.post(reverse("courses:document_archive", args=[document.pk]))
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.ARCHIVED)
        self.assertRedirects(submit(), url)
        self.assertRedirects(submit(), url)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.READY)
        self.assertEqual(document.approved_by, self.course.created_by)
        self.assertEqual(self.course.documents.count(), 1)
        self.assertEqual(document.processing_jobs.count(), 1)
        self.parse.assert_called_once()

    def test_library_handout_survives_failed_generation_and_retries(self):
        data = handout().read()
        def upload_library(name):
            return self.client.post(reverse("courses:material_upload"), {
                "course": self.course.pk, "document_type": "handout", "file": SimpleUploadedFile(name, data),
            })

        first = upload_library("source.pdf")
        self.assertEqual(first.status_code, 302)
        self.assertEqual(upload_library("renamed.pdf").url, first.url)
        self.parse.assert_not_called()
        document = self.course.documents.get()
        stored_path = document.file.name
        self.parse.side_effect = OpenAIError("unavailable")
        self.client.post(self.url, {"handout": SimpleUploadedFile("source.pdf", data)})
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.FAILED)
        self.parse.side_effect = None
        self.client.post(self.url, {"handout": SimpleUploadedFile("retry.pdf", data)})
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(document.file.name, stored_path)
        self.assertEqual(document.processing_jobs.count(), 2)
        self.assertEqual(self.course.documents.count(), 1)
        self.assertEqual(self.course.lectures.count(), 1)

    def test_handout_upload_does_not_reclassify_existing_outline(self):
        data = handout().read()
        self.client.post(reverse("courses:material_upload"), {
            "course": self.course.pk, "document_type": "outline", "file": SimpleUploadedFile("outline.pdf", data),
        })
        response = self.client.post(self.url, {"handout": SimpleUploadedFile("notes.pdf", data)})
        document = self.course.documents.get()
        self.assertRedirects(response, reverse("courses:document_detail", args=[document.pk]))
        self.assertEqual(document.document_type, Document.DocumentType.OUTLINE)
        self.parse.assert_not_called()

    def test_existing_handout_lecture_is_enriched_without_outline_history(self):
        self.parse.side_effect = merged_response
        lecture = self.course.lectures.create(
            number=4, title="Loops", description="Original", is_verified=True, discovery_source="inferred",
        )
        topic = lecture.topics.create(title="For", description="Original notes", is_verified=True)
        detail = reverse("courses:course_detail", args=[self.course.pk])
        self.assertContains(self.client.get(detail), "Improve existing lectures")
        response = self.client.post(self.url, {"handout": handout()}, follow=True)
        self.assertContains(response, "Approve merged lecture")
        payload = json.loads(self.parse.call_args.kwargs["input"])
        self.assertEqual(payload["lecture"]["notes"], "Original")
        self.assertEqual(payload["lecture"]["topics"][0]["notes"], "Original notes")
        self.assertEqual(payload["material"]["topics"][0]["notes"], "Repeat a block.")
        document = self.course.documents.get()
        self.assertEqual(self.course.lectures.get().pk, lecture.pk)
        self.assertEqual(lecture.topics.get().description, "Original notes")
        self.client.post(reverse("courses:approve_handout", args=[self.course.pk, document.pk]), {
            "job": document.processing_jobs.get().pk, "reviewed": "yes",
        })
        self.assertIn("## 1. For\n\nRepeat a block.", self.course.lectures.get().description)
        topic.refresh_from_db()
        self.assertEqual(topic.description, "Original notes")
        page = self.client.get(detail)
        self.assertNotContains(page, "<h6>Topics</h6>")
        self.assertContains(page, "Repeat a block.", count=1)
        self.assertContains(page, reverse("courses:document_detail", args=[document.pk]))

    @override_settings(HANDOUT_QUEUE=True)
    def test_queued_handout_matches_lecture_created_before_worker_runs(self):
        self.parse.side_effect = merged_response
        self.client.post(self.url, {"handout": handout()})
        lecture = self.course.lectures.create(number=1, title="Loops")
        call_command("process_handouts", once=True)
        self.assertEqual(self.course.lectures.get().pk, lecture.pk)
        job = self.course.documents.get().processing_jobs.get()
        self.assertEqual(job.processing_report["proposals"][0]["id"], lecture.pk)
        self.assertEqual(job.processing_report["lecture_ids"], [])

    @override_settings(PDF_MAX_CHARS=5)
    def test_text_limit_stops_generation(self):
        response = self.client.post(self.url, {"handout": handout()}, follow=True)
        self.assertContains(response, "Too much extracted text")
        self.parse.assert_not_called()

    @override_settings(PDF_MAX_PAGES=1)
    def test_page_limit_uses_settings(self):
        response = self.client.post(self.url, {"handout": handout()}, follow=True)
        self.assertContains(response, "Page limit exceeded (maximum 1)")
        self.parse.assert_not_called()

    @override_settings(AI_MAX_BATCHES=1)
    @patch("apps.ingestion.services.handouts.BATCH_SIZE", 25)
    def test_batch_limit_rolls_back(self):
        self.client.post(self.url, {"handout": handout()})
        self.parse.assert_called_once()
        self.assertFalse(self.course.lectures.exists())

    @override_settings(HANDOUTS_PER_DAY=1)
    def test_daily_limit(self):
        self.client.post(self.url, {"handout": handout()})
        response = self.client.post(self.url, {"handout": handout()}, follow=True)
        self.assertContains(response, "Daily handout limit reached")
        self.parse.assert_called_once()

    @override_settings(HANDOUT_QUEUE=True)
    def test_queue_approval_and_access(self):
        response = self.client.post(self.url, {"handout": handout()}, follow=True)
        self.assertContains(response, "Handout queued")
        self.parse.assert_not_called()
        document = self.course.documents.get()
        call_command("process_handouts", once=True)
        call_command("process_handouts", once=True)
        self.parse.assert_called_once()
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.NEEDS_REVIEW)
        self.assertFalse(self.course.lectures.get().is_verified)
        detail = reverse("courses:course_detail", args=[self.course.pk])
        review = self.client.get(detail)
        self.assertContains(review, "Approve reviewed handout")
        self.assertContains(review, f'id="review-{document.pk}"')
        for page in (reverse("courses:document_list"), reverse("courses:document_detail", args=[document.pk])):
            self.assertContains(self.client.get(page), f'href="{detail}#review-{document.pk}"')
        url = reverse("courses:approve_handout", args=[self.course.pk, document.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(make_account("stranger", Role.TEACHER))
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.course.created_by)
        self.assertRedirects(self.client.post(url), detail)
        document.refresh_from_db()
        self.assertEqual(document.approved_by, self.course.created_by)
        self.assertEqual(document.status, Document.Status.READY)
        self.assertTrue(self.course.lectures.get().topics.get().is_verified)
        self.assertEqual(self.client.post(url).status_code, 404)

    @override_settings(HANDOUT_QUEUE=True)
    def test_archive_before_worker_prevents_generation(self):
        self.client.post(self.url, {"handout": handout()})
        self.course.is_active = False
        self.course.save()
        call_command("process_handouts", once=True)
        self.parse.assert_not_called()
        self.assertEqual(self.course.documents.get().status, Document.Status.FAILED)

    @override_settings(HANDOUT_QUEUE=True)
    def test_changed_file_is_rejected_before_processing(self):
        self.client.post(self.url, {"handout": handout()})
        document = self.course.documents.get()
        with document.file.open("wb") as stored:
            stored.write(b"changed after upload")
        call_command("process_handouts", once=True)
        self.parse.assert_not_called()
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.FAILED)
        self.assertFalse(self.course.lectures.exists())

    @override_settings(HANDOUT_QUEUE=True)
    def test_failed_job_retries_same_file(self):
        upload = handout()
        self.client.post(self.url, {"handout": upload})
        self.parse.side_effect = OpenAIError("unavailable")
        call_command("process_handouts", once=True)
        self.assertEqual(self.course.documents.get().status, Document.Status.FAILED)
        self.assertFalse(self.course.lectures.exists())
        self.parse.side_effect = None
        upload.seek(0)
        self.client.post(self.url, {"handout": upload})
        call_command("process_handouts", once=True)
        self.assertEqual(self.course.documents.get().status, Document.Status.NEEDS_REVIEW)
        self.assertEqual(self.course.lectures.count(), 1)

    def test_scanned_pdf_uses_real_ocr(self):
        with pymupdf.open() as source, pymupdf.open() as scanned:
            page = source.new_page(width=480, height=200)
            page.insert_text((40, 100), "Computer Science", fontsize=36)
            image = page.get_pixmap(dpi=160)
            scan = scanned.new_page(width=480, height=200)
            scan.insert_image(scan.rect, pixmap=image)
            self.assertFalse(scan.get_text().strip())
            upload = SimpleUploadedFile("scan.pdf", scanned.tobytes(), "application/pdf")
        self.client.post(self.url, {"handout": upload})
        self.parse.assert_called_once()
        self.assertIn("Computer Science", self.parse.call_args.kwargs["input"])

    @override_settings(HANDOUT_QUEUE=True)
    def test_deleting_during_ocr_stops_before_next_scan(self):
        with pymupdf.open() as pdf:
            for _ in range(2):
                pdf.new_page().draw_rect((20, 20, 80, 80), fill=(0, 0, 1))
            upload = SimpleUploadedFile("scan.pdf", pdf.tobytes(), "application/pdf")
        self.client.post(self.url, {"handout": upload})
        doc = self.course.documents.get()

        def delete_during_scan(page):
            self.client.post(reverse("courses:document_delete", args=[doc.pk]), {"confirm": "delete"})
            return "Scanned text"

        with patch("apps.ingestion.services.handouts.recognize_page", side_effect=delete_during_scan) as scan:
            call_command("process_handouts", once=True)
        scan.assert_called_once()
        self.parse.assert_not_called()
        self.assertFalse(self.course.documents.exists())

    def test_graphic_cover_does_not_block_later_pages(self):
        with pymupdf.open() as pdf:
            cover = pdf.new_page()
            cover.draw_rect((20, 20, 80, 80), fill=(0, 0, 1))
            pdf.new_page().insert_text((50, 50), "Readable chapter")
            upload = SimpleUploadedFile("cover.pdf", pdf.tobytes(), "application/pdf")
        response = self.client.post(self.url, {"handout": upload}, follow=True)
        self.assertIn("[Page 2]", self.parse.call_args.kwargs["input"])
        self.assertContains(response, "OCR could not read")
        self.assertEqual(self.course.documents.get().processing_jobs.get().processing_report["skipped_pages"], [1])

    def test_unreadable_document_stops_before_ai(self):
        with pymupdf.open() as pdf:
            pdf.new_page()
            upload = SimpleUploadedFile("blank.pdf", pdf.tobytes(), "application/pdf")
        response = self.client.post(self.url, {"handout": upload}, follow=True)
        self.assertContains(response, "No readable text")
        self.parse.assert_not_called()

    def test_invalid_file_and_api_failure_leave_no_records(self):
        self.client.post(self.url, {"handout": SimpleUploadedFile("bad.pdf", b"bad")})
        self.parse.assert_not_called()
        self.parse.side_effect = OpenAIError("unavailable")
        self.client.post(self.url, {"handout": handout()})
        self.parse.assert_called_once()
        self.client_factory.assert_called_once()
        self.assertEqual(self.client_factory.call_args.kwargs["base_url"], "https://api.openai.com/v1")
        self.assertEqual(self.parse.call_args.kwargs["model"], "gpt-5.4-mini")
        self.assertFalse(self.course.documents.exists())
        self.assertFalse(self.course.lectures.exists())

    def test_quota_and_temporary_limits_have_distinct_messages(self):
        for code, message in [
            ("credit_balance_exhausted", "check API billing"),
            ("rate_limit_exceeded", "Wait a moment"),
        ]:
            with self.subTest(code=code):
                self.parse.side_effect = RateLimitError(
                    "Limit reached", response=Mock(status_code=429), body={"code": code}
                )
                response = self.client.post(self.url, {"handout": handout()}, follow=True)
                self.assertContains(response, message)
                self.assertFalse(self.course.documents.exists())

    def test_only_owner_can_upload_to_active_course(self):
        self.course.is_active = False
        self.course.save()
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.client.force_login(make_account("other", Role.TEACHER))
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.client.force_login(make_account("student", Role.STUDENT))
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.parse.assert_not_called()
