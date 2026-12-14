from unittest.mock import Mock, patch

import pymupdf
from django.core.management import call_command
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from openai import OpenAIError, RateLimitError

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from .services.handouts import Outline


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
        client = self.enterContext(patch("apps.ingestion.services.handouts.OpenAI"))
        self.client_factory = client
        self.parse = client.return_value.__enter__.return_value.responses.parse
        self.parse.return_value.status = "completed"
        self.parse.return_value.output_parsed = Outline(lectures=[{
            "title": "Loops", "description": "Iteration",
            "topics": [{"title": "For", "description": "Repeat a block."}],
        }])

    @patch("apps.ingestion.services.handouts.BATCH_SIZE", 25)
    def test_all_pages_append_and_duplicate_is_rejected(self):
        self.course.lectures.create(number=4, title="Existing")
        upload = handout()
        response = self.client.post(self.url, {"handout": upload}, follow=True)
        self.assertContains(response, "Ready for review: 1 lecture and 1 topic.")
        inputs = "".join(call.kwargs["input"] for call in self.parse.call_args_list)
        self.assertIn("First section", inputs)
        self.assertIn("Final section", inputs)
        self.assertGreater(self.parse.call_count, 1)
        lecture = self.course.lectures.get(number=5)
        self.assertEqual(lecture.topics.get().title, "For")
        self.assertFalse(lecture.is_verified)
        self.assertEqual(self.course.documents.get().total_pages, 2)
        upload.seek(0)
        self.parse.reset_mock()
        self.client.post(self.url, {"handout": upload})
        self.parse.assert_not_called()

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
