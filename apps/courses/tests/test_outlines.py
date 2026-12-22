import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from apps.courses.storage import PrivateDocumentStorage
from apps.ingestion.models import OutlineVersion
from apps.ingestion.services.outlines import import_outline, MAX_BYTES


def section(title, first=1, last=1):
    return {"title": title, "start_page": first, "end_page": last,
            "start_anchor": title, "heading_type": "explicit"}


class OutlineImportTests(AccountTestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(PRIVATE_MEDIA_ROOT=folder, OPENAI_API_KEY=""))
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", PrivateDocumentStorage()))
        self.owner = make_account("author", Role.TEACHER)
        self.client.force_login(self.owner)
        self.course = Course.objects.create(code="CS4", title="Computing", created_by=self.owner)
        with pymupdf.open() as pdf:
            for text in ("Containers\nArrays\nIndexes\nStacks", "Continuing stacks"):
                pdf.new_page().insert_text((50, 50), text)
            self.pdf = pdf.tobytes()
        self.document = Document.objects.create(
            course=self.course, uploaded_by=self.owner, file=SimpleUploadedFile("notes.pdf", self.pdf),
            original_filename="notes.pdf", total_pages=2, file_size=len(self.pdf),
            file_hash=hashlib.sha256(self.pdf).hexdigest(),
        )
        self.data = {
            "schema_version": "1.0", "course_code": "CS4", "course_title": "Computing",
            "document_sha256": self.document.file_hash, "total_physical_pages": 2,
            "lectures": [{**section("Containers", 1, 2), "lecture_number": 1, "topics": [
                {**section("Arrays"), "topic_number": 1, "subtopics": [section("Indexes")]},
                {**section("Stacks", 1, 2), "topic_number": 2, "subtopics": []},
            ]}],
            "identified_gaps": [{"page": 2, "issue": "Missing diagram"}],
            "supplementary_content": [{"lecture_number": 1, "topic_number": 2, "content": "Example stack"}],
        }

    def url(self, name="outlines", *args):
        return reverse("courses:" + name, args=[self.document.pk, *args])

    def submit(self, raw=None):
        if raw is None:
            raw = json.dumps(self.data).encode()
        return import_outline(self.document, self.owner, SimpleUploadedFile("draft.json", raw))

    def course_url(self):
        return reverse("courses:course_outlines", args=[self.course.pk])

    def test_english_checks_cover_nested_titles_and_notes_but_allow_source_anchors(self):
        self.data["lectures"][0]["start_anchor"] = "উদাহরণ"
        self.data["lectures"][0]["topics"][0]["subtopics"][0]["title"] = "उदाहरण"
        with self.assertRaisesMessage(ValidationError, "Non-English"):
            self.submit()
        self.data["lectures"][0]["topics"][0]["subtopics"][0]["title"] = "Indexes"
        self.data["supplementary_content"][0]["content"] = "একটি উদাহরণ"
        with self.assertRaisesMessage(ValidationError, "Non-English"):
            self.submit()
        self.assertFalse(OutlineVersion.objects.exists())
        self.data["supplementary_content"] = []
        self.assertEqual(self.submit().version, 1)

    def test_course_and_material_shortcuts(self):
        for name in ("courses:course_list", "courses:document_list"):
            page = self.client.get(reverse(name))
            self.assertContains(page, "Actions")
            self.assertNotContains(page, self.course_url())
        for url in (reverse("courses:course_detail", args=[self.course.pk]), self.url("document_detail")):
            self.assertContains(self.client.get(url), self.course_url())
        page = self.client.get(self.course_url())
        self.assertContains(page, 'accept=".pdf,application/pdf"')
        self.assertNotContains(page, "notes.pdf")
        self.assertNotContains(page, "ChatGPT")
        self.assertNotContains(page, "JSON")

    def test_material_upload_accepts_outline_pdf(self):
        url = reverse("courses:material_upload")
        page = self.client.get(url)
        self.assertContains(page, 'value="outline"')
        self.assertNotContains(page, 'name="outline"')
        self.assertNotContains(page, "JSON")
        self.document.delete()
        response = self.client.post(url, {
            "course": self.course.pk, "document_type": "outline",
            "file": SimpleUploadedFile("outline.pdf", self.pdf),
        })
        self.document = self.course.documents.get(document_type="outline")
        self.assertRedirects(response, self.url("document_detail"))
        self.assertContains(self.client.get(self.course_url()), "outline.pdf")
        self.assertFalse(self.document.processing_jobs.exists())
        self.client.post(self.url("document_archive"))
        self.assertNotContains(self.client.get(self.course_url()), "outline.pdf")

    def test_direct_outline_upload_enforces_course_type_and_duplicates(self):
        self.document.delete()
        response = self.client.post(self.course_url(), {
            "title": "Syllabus", "course": 999, "document_type": "other",
            "file": SimpleUploadedFile("syllabus.pdf", self.pdf),
        })
        self.document = self.course.documents.get(document_type="outline")
        self.assertRedirects(response, self.url("document_detail"))
        duplicate = self.client.post(self.course_url(), {"file": SimpleUploadedFile("copy.pdf", self.pdf)})
        self.assertContains(duplicate, "already exists")

    def test_outline_rejects_json_and_fake_pdfs(self):
        for name in ("outline.json", "outline.pdf"):
            response = self.client.post(self.course_url(), {"file": SimpleUploadedFile(name, b"{}")})
            self.assertIn("file", response.context["form"].errors)
        self.assertFalse(self.course.documents.filter(document_type="outline").exists())

    def test_shared_page_continuation_and_versioned_round_trip(self):
        self.assertEqual(self.submit().version, 1)
        first = OutlineVersion.objects.get()
        self.assertEqual(first.payload, self.data)
        self.assertEqual(first.warnings, [])
        self.assertEqual(first.imported_by, self.owner)
        page = self.client.get(self.url())
        for value in ("Indexes", "Missing diagram", "AI suggestions", "Example stack"):
            self.assertContains(page, value)
        self.assertRaisesMessage(ValidationError, "already stored", self.submit, json.dumps(self.data, indent=2).encode())
        self.data["lectures"][0]["title"] = "Updated title"
        self.assertEqual(self.submit().version, 2)
        self.assertNotContains(self.client.get(self.url("outline_version", 1)), "Updated title")
        self.assertEqual(self.client.get(self.url("outline_export", 1)).json(), first.payload)
        self.assertEqual(self.client.get(self.url("outline_export", 2)).json(), self.data)
        self.assertFalse(self.course.lectures.exists())
        self.assertEqual(Path(self.document.file.path).read_bytes(), self.pdf)
        self.assertFalse(self.document.processing_jobs.exists())

    def test_bad_json_and_identity_rejected_without_drafts(self):
        for raw in (b"{}", b'{"a":1,"a":2}', b"{bad", b"null", b"[]" * MAX_BYTES, b"\xff"):
            self.assertRaises(ValidationError, self.submit, raw)
        for key, value in [("schema_version", "2.0"), ("course_code", "WRONG"), ("document_sha256", "a"*64),
                           ("total_physical_pages", 3), ("course_title", "Wrong"), ("unexpected", True)]:
            with self.subTest(key=key):
                self.assertRaises(ValidationError, self.submit, json.dumps({**self.data, key: value}).encode())
        self.assertFalse(OutlineVersion.objects.exists())

    def test_invalid_tree_and_missing_references(self):
        first, second = self.data["lectures"][0]["topics"]
        for item, key, value in [
            (first, "end_page", 0), (first, "end_page", 2), (second, "end_page", 3),
            (second, "topic_number", 1), (second, "topic_number", "2"),
            (first["subtopics"][0], "end_page", 2), (self.data["identified_gaps"][0], "page", 4),
            (self.data["supplementary_content"][0], "topic_number", 10),
        ]:
            with self.subTest(key=key, value=value), patch.dict(item, {key: value}):
                self.assertRaises(ValidationError, self.submit)
        self.assertFalse(OutlineVersion.objects.exists())

    def test_uncertain_anchors_and_uncovered_pages_are_visible(self):
        first, second = self.data["lectures"][0]["topics"]
        first["heading_type"] = "implicit"
        first["start_anchor"] = "Missing start"
        second.update(start_anchor=None, end_page=1)
        self.submit()
        page = self.client.get(self.url())
        self.assertContains(page, "inferred heading")
        self.assertContains(page, "unique start anchor", count=2)
        self.assertContains(page, "outside all topic ranges")

    def test_changed_pdf_rejected(self):
        Path(self.document.file.path).write_bytes(b"Changed")
        self.assertRaisesMessage(ValidationError, "stored PDF has changed", self.submit)
        self.assertFalse(OutlineVersion.objects.exists())

    def test_out_of_order_anchors_on_shared_page_flagged(self):
        first, second = self.data["lectures"][0]["topics"]
        first["start_anchor"], second["start_anchor"] = "Stacks", "Arrays"
        self.submit()
        self.assertContains(self.client.get(self.url()), "starts at or before a previous anchor")

    def test_missing_pdf_and_inactive_course(self):
        Path(self.document.file.path).unlink()
        self.assertRaisesMessage(ValidationError, "Cannot read the original PDF", self.submit)
        self.course.is_active = False
        self.course.save()
        self.assertEqual(self.client.post(self.course_url()).status_code, 403)
        self.assertFalse(OutlineVersion.objects.exists())

    def test_authorization_and_archival(self):
        self.submit()
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(csrf.post(self.course_url()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 302)
        for account, expected in [(make_account("stranger", Role.TEACHER), 404),
                                  (make_account("student", Role.STUDENT), 403)]:
            self.client.force_login(account)
            for url in (self.url(), self.course_url(),
                        self.url("outline_version", 1), self.url("outline_export", 1)):
                self.assertEqual(self.client.get(url, HTTP_ACCEPT="application/json").status_code, expected)
            self.assertEqual(self.client.post(self.course_url()).status_code, expected)
        self.client.force_login(self.owner)
        self.document.status = Document.Status.ARCHIVED
        self.document.save()
        self.assertEqual(self.client.post(self.url()).status_code, 405)
        self.assertContains(self.client.get(self.url()), "Draft version 1")
        self.assertEqual(OutlineVersion.objects.count(), 1)
