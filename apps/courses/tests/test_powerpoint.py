from io import BytesIO
from struct import pack
from unittest.mock import patch

from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from pptx import Presentation

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document, LecturePresentation, PresentationSlide


def pptx(name="Lecture 5.pptx", text="Branching and conditions"):
    deck = Presentation()
    for title, body in [(text, "if (x < 5)"), ("Example", "Check the boundary")]:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    stream = BytesIO()
    deck.save(stream)
    return SimpleUploadedFile(name, stream.getvalue())


def legacy_streams():
    # Minimal MS-PPT streams with two slides, a textbox and a separate notes list.
    def record(kind, body=b"", flags=0):
        return pack("<HHI", flags, kind, len(body)) + body

    listing = (record(1011, pack("<I", 2)) + record(4008, b"Control flow") +
               record(1011, pack("<I", 3)) + record(4000, "Decision".encode("utf-16-le")))
    doc = record(1000, record(4080, listing, 15) + record(4080, record(4008, b"Private notes"), 47))
    first = record(1006, record(0xF00D, record(4008, b"Test the condition")))
    data = doc + first + record(1006)
    directory = record(6002, pack("<IIII", (3 << 20) | 1, 0, len(doc), len(doc) + len(first)))
    user_edit = record(4085, pack("<IIII", 0, 0, 0, len(data)))
    return {
        "Current User": record(4086, pack("<III", 20, 0xE391C05F, len(data) + len(directory))),
        "PowerPoint Document": data + directory + user_edit,
    }


class PowerPointLectureTests(AccountTestCase):
    def setUp(self):
        self.teacher = make_account("slides-owner", Role.TEACHER)
        self.client.force_login(self.teacher)
        self.course = Course.objects.create(code="CS201", title="Programming", created_by=self.teacher)
        self.lecture = self.course.lectures.create(number=5, title="Conditions", description="Existing overview",
                                                   is_verified=True)
        self.topic = self.lecture.topics.create(title="Flowcharts", description="Teacher notes", is_verified=True)
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", InMemoryStorage()))
        self.upload = reverse("courses:material_upload")
        self.detail = reverse("courses:course_detail", args=[self.course.pk])

    def submit(self, file, **data):
        return self.client.post(self.upload, {
            "course": self.course.pk, "document_type": "pptx", "file": file, **data,
        })

    def test_previous_slide_upload_url_uses_the_shared_form(self):
        previous = reverse("courses:pptx_upload")
        page = self.client.get(previous, {"course": self.course.pk, "lecture_number": 5})
        self.assertTemplateUsed(page, "courses/material_upload.html")
        self.assertEqual(page.context["form"]["document_type"].value(), "pptx")
        response = self.client.post(previous, {"course": self.course.pk, "presentation": pptx()})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.lecture.presentations.count(), 1)

    def test_lecture_slides_label_and_material_columns(self):
        self.assertContains(self.client.get(self.upload), '<option value="pptx">Lecture Slides</option>', html=True)
        self.submit(pptx())
        library = self.client.get(reverse("courses:document_list"), {"type": "pptx"})
        self.assertContains(library, '<option value="pptx" selected>Lecture Slides</option>', html=True)
        self.assertContains(library, "<td>Lecture Slides</td>", html=True)
        self.assertNotContains(library, "<th>Size</th>")
        self.assertContains(library, "<td", count=7)

    def test_attach_existing_lecture_and_keep_notes(self):
        link = f"{self.upload}?course={self.course.pk}&amp;type=pptx&amp;lecture_number=5"
        self.assertContains(self.client.get(self.detail), link)
        form = self.client.get(self.upload, {"course": self.course.pk, "type": "pptx", "lecture_number": 5})
        self.assertContains(form, 'accept=".ppt,.pptx"')
        self.assertEqual(form.context["form"]["lecture_number"].value(), "5")
        upload = pptx("CS201_Lec05.pptx")
        response = self.submit(upload)
        self.assertEqual(response.status_code, 302)
        deck = LecturePresentation.objects.get()
        self.assertEqual(deck.lecture_id, self.lecture.pk)
        self.assertEqual(self.course.lectures.count(), 1)
        self.assertEqual(deck.slides.count(), 2)
        self.assertEqual(response.url, f"{self.detail}?presentation={deck.pk}#presentation-{deck.pk}")
        page = self.client.get(response.url)
        self.assertContains(page, "Branching and conditions", count=1)
        self.assertContains(page, "if (x &lt; 5)")
        self.assertContains(page, "Check the boundary")
        self.assertContains(page, "Existing overview")
        self.assertContains(page, "Teacher notes")
        self.lecture.refresh_from_db()
        self.topic.refresh_from_db()
        self.assertTrue(self.lecture.is_verified and self.topic.is_verified)
        upload.seek(0)
        self.assertEqual(self.submit(upload).url, response.url)
        self.assertEqual(Document.objects.count(), 1)
        self.assertEqual(LecturePresentation.objects.count(), 1)
        self.assertEqual(PresentationSlide.objects.count(), 2)

    def test_reupload_reconnects_a_recreated_lecture_without_replacing_notes(self):
        data = pptx().read()
        self.submit(SimpleUploadedFile("Lecture 5.pptx", data))
        document = self.course.documents.get()
        path = document.file.name
        document.status = Document.Status.READY
        document.processing_version = "enrichment-v1"
        document.approved_by = self.teacher
        document.approved_at = document.processed_at
        document.save()
        history = document.processing_jobs.create(status="succeeded", processing_report={"merge_lecture": self.lecture.pk})
        self.lecture.delete()
        replacement = self.course.lectures.create(number=5, title="Replacement", description="New notes")
        self.course.lectures.create(number=7, title="Unrelated")
        response = self.submit(SimpleUploadedFile("Lecture 5.pptx", data))
        self.assertEqual(response.status_code, 302)
        deck = replacement.presentations.get()
        self.assertEqual(deck.document_id, document.pk)
        self.assertEqual(deck.document.file.name, path)
        self.assertEqual(deck.document.processing_jobs.get(), history)
        self.assertIsNone(deck.document.approved_at)
        self.assertEqual(deck.document.processing_version, "pptx-v1")
        self.assertEqual(deck.slides.count(), 2)
        replacement.refresh_from_db()
        self.assertEqual(replacement.description, "New notes")

    def test_repeat_upload_restores_archive_and_leaves_approved_merge_alone(self):
        data = pptx().read()
        response = self.submit(SimpleUploadedFile("notes.pptx", data), lecture_number=5)
        document = self.course.documents.get()
        document.status = Document.Status.READY
        document.processing_version = "enrichment-v1"
        document.approved_by = self.teacher
        document.approved_at = document.processed_at
        document.save()
        self.client.post(reverse("courses:document_archive", args=[document.pk]))
        repeat = self.submit(SimpleUploadedFile("notes.pptx", data), merge="yes")
        self.assertEqual(repeat.url, response.url)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.READY)
        self.assertFalse(document.processing_jobs.exists())
        self.assertEqual(self.lecture.presentations.count(), 1)

    def test_same_file_across_lectures_shares_storage_and_keeps_separate_reviews(self):
        data = pptx().read()
        first = self.submit(SimpleUploadedFile("Lecture 5.pptx", data))
        other = self.course.lectures.create(number=6, title="Another lecture")
        second = self.submit(SimpleUploadedFile("Lecture 5.pptx", data), lecture_number=6)
        self.assertEqual(second.status_code, 302)
        self.assertNotEqual(first.url, second.url)
        original = self.lecture.presentations.get()
        reused = other.presentations.get()
        self.assertNotEqual(original.document_id, reused.document_id)
        self.assertEqual(original.document.file.name, reused.document.file.name)
        self.assertEqual(reused.slides.count(), 2)
        for number, url in [(5, first.url), (6, second.url), (None, second.url)]:
            repeat = self.submit(SimpleUploadedFile("renamed.pptx", data), lecture_number=number or "")
            self.assertEqual(repeat.url, url)
        self.assertEqual(self.course.documents.count(), 2)
        self.assertEqual(PresentationSlide.objects.count(), 4)
        self.client.post(reverse("courses:document_archive", args=[original.document_id]))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("courses:document_delete", args=[original.document_id]), {"confirm": "delete"})
        self.assertFalse(Document.objects.filter(pk=original.document_id).exists())
        with reused.document.file.open("rb") as stored:
            self.assertEqual(stored.read(), data)

    @override_settings(HANDOUT_QUEUE=True, OPENAI_API_KEY="test")
    def test_repeated_merge_submissions_reuse_one_job(self):
        data = pptx().read()
        for name in ("Lecture 5.pptx", "another name.pptx", "Lecture 99.pptx"):
            response = self.submit(SimpleUploadedFile(name, data), merge="yes")
            self.assertEqual(response.status_code, 302)
        doc = self.course.documents.get()
        self.assertEqual(doc.processing_jobs.count(), 1)
        self.assertEqual(doc.processing_jobs.get().processing_report["merge_lecture"], self.lecture.pk)
        self.assertEqual(PresentationSlide.objects.count(), 2)
        response = self.client.post(reverse("courses:enrich_lectures", args=[doc.pk]), {"merge": "yes"}, follow=True)
        self.assertNotContains(response, "already queued")
        self.assertEqual(doc.processing_jobs.count(), 1)

    def test_legacy_ppt_uses_slide_order_and_ignores_notes(self):
        streams = legacy_streams()
        with patch("apps.ingestion.services.ppt_extractor.olefile.OleFileIO") as reader:
            reader.return_value.__enter__.return_value.openstream.side_effect = lambda name: BytesIO(streams[name])
            response = self.submit(SimpleUploadedFile("Lecture 5 .PPT", b"binary presentation"))
            repeat = self.submit(SimpleUploadedFile("renamed.ppt", b"binary presentation"))
            self.assertEqual(response.url, repeat.url)
        self.assertEqual(response.status_code, 302)
        deck = self.lecture.presentations.get()
        self.assertEqual(list(deck.slides.values_list("extracted_text", flat=True)),
                         ["Control flow\nTest the condition", "Decision"])
        self.assertNotContains(self.client.get(self.detail), "Private notes")
        download = self.client.get(reverse("courses:document_download", args=[deck.document_id]))
        self.assertEqual(download["Content-Type"], "application/vnd.ms-powerpoint")
        download.close()

    def test_separate_decks_and_archive_restore(self):
        self.submit(pptx("examples.pptx"), lecture_number=5)
        self.submit(pptx("Lecture 5 extra.pptx", "Nested conditions"))
        self.assertEqual(self.lecture.presentations.count(), 2)
        first = self.lecture.presentations.order_by("pk").first()
        self.client.post(reverse("courses:document_archive", args=[first.document_id]))
        page = self.client.get(self.detail)
        self.assertNotContains(page, "Branching and conditions")
        self.assertContains(page, "Nested conditions")
        self.client.post(reverse("courses:document_restore", args=[first.document_id]))
        self.assertContains(self.client.get(self.detail), "Branching and conditions")

    def test_bad_files_numbers_and_unmanaged_courses_do_not_attach(self):
        self.assertContains(self.submit(SimpleUploadedFile("Lecture 5.ppt", b"bad file")), "Unable to read")
        self.assertContains(self.submit(pptx("notes.pptx")), "Enter the lecture number")
        self.assertContains(self.submit(pptx("Lecture 6.pptx"), lecture_number=5), "different lecture")
        self.assertContains(self.submit(pptx("Lecture 6.pptx")), "Select an existing lecture number")
        self.client.force_login(make_account("other-slides", Role.TEACHER))
        self.assertIn("course", self.submit(pptx()).context["form"].errors)
        self.assertFalse(Document.objects.exists())
        self.assertEqual(self.course.lectures.count(), 1)

    def test_first_lecture_requires_confirmation(self):
        self.course = Course.objects.create(code="CS202", title="New course", created_by=self.teacher)
        self.assertContains(self.submit(pptx("Lecture 1.pptx")), "confirm its creation")
        self.assertFalse(self.course.lectures.exists())
        response = self.submit(pptx("Lecture 1.pptx"), confirm_create_lecture="on", lecture_title="Introduction")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.course.lectures.get().number, 1)

    def test_upload_redirects_to_correct_lecture_page(self):
        for number in range(6, 16):
            lecture = self.course.lectures.create(number=number, title=f"Unit {number}")
        response = self.submit(pptx("Lecture 15.pptx"))
        deck = lecture.presentations.get()
        self.assertEqual(response.url, f"{self.detail}?page=2&presentation={deck.pk}#presentation-{deck.pk}")
        self.assertNotContains(self.client.get(self.detail), "Branching and conditions")
        self.assertContains(self.client.get(response.url), "Branching and conditions")
