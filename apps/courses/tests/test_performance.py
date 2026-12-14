from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection
from django.test import Client, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.duplication import copy_course
from apps.courses.models import Course, Document
from apps.ingestion.services.handouts import OUTLINE_VERSION, LectureDraft, append_drafts


class CataloguePerformanceTests(AccountTestCase):
    def setUp(self):
        self.teacher = make_account("owner", Role.TEACHER)
        self.client.force_login(self.teacher)
        self.course = Course.objects.create(code="CS", title="Programming", created_by=self.teacher)
        self.detail = reverse("courses:course_detail", args=[self.course.pk])

    def test_large_course(self):
        drafts = [
            LectureDraft(title=f"Section {i}", description="Overview", topics=[
                {"title": f"Topic {j}", "description": "Study notes. " * 60}
                for j in range(10)
            ]) for i in range(1, 61)
        ]
        with CaptureQueriesContext(connection) as queries:
            report = append_drafts(self.course, drafts, missing_only=True)
        self.assertLessEqual(len(queries), 12)
        self.assertEqual(len(report["topic_ids"]), 600)
        with CaptureQueriesContext(connection) as queries:
            copy_course(self.course, Course(code="COPY", title="Copy"), self.teacher)
        self.assertLessEqual(len(queries), 18)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.detail)
        self.assertLessEqual(len(queries), 10)
        self.assertLess(len(response.content), 350_000)
        self.assertContains(response, "Section 1")
        self.assertNotContains(response, "Section 60")
        self.assertContains(self.client.get(self.detail, {"page": 6}), "Section 60")
        with CaptureQueriesContext(connection) as queries:
            repeat = append_drafts(self.course, drafts, missing_only=True)
        self.assertLessEqual(len(queries), 3)
        self.assertEqual(repeat["topic_ids"], [])
        self.assertEqual(repeat["lecture_ids"], [])

    def outline(self, index, **kwargs):
        return self.course.documents.create(
            uploaded_by=self.teacher, original_filename=f"outline-{index}.pdf",
            file="outline.pdf", file_hash=f"{index:064x}", file_size=100, total_pages=1,
            document_type=Document.DocumentType.OUTLINE, **kwargs,
        )

    def test_review_links_include_off_page_additions(self):
        for number in range(1, 12):
            lecture = self.course.lectures.create(number=number, title=f"Unit {number}")
        topic = lecture.topics.create(title="New topic", description="Review this explanation")
        document = self.outline(1, processing_version=OUTLINE_VERSION, status=Document.Status.NEEDS_REVIEW)
        document.processing_jobs.create(status="succeeded", processing_report={
            "lecture_ids": [], "affected_ids": [lecture.pk], "topic_ids": [topic.pk],
        })
        response = self.client.get(self.detail)
        self.assertContains(response, f'href="?page=2#topic-{topic.pk}"')
        self.assertContains(response, "Review this explanation")
        self.assertNotContains(response, f'id="topic-{topic.pk}"')
        second = self.client.get(self.detail, {"page": 2})
        self.assertContains(second, f'id="topic-{topic.pk}"')
        self.assertContains(second, f'href="#topic-{topic.pk}"')
        edit = reverse("courses:lecture_edit", args=[self.course.pk, lecture.pk])
        response = self.client.post(edit, {"number": 11, "title": "Updated"})
        self.assertRedirects(response, f"{self.detail}?page=2#lecture-{lecture.pk}")

    def test_paginated_lists(self):
        for index in range(21):
            Course.objects.create(code=f"ZZ{index:02}", title="Other", created_by=self.teacher)
        url = reverse("courses:course_list")
        self.assertNotContains(self.client.get(url), "ZZ20")
        self.assertContains(self.client.get(url, {"page": 2}), "ZZ20")
        for index in range(13):
            self.outline(index)
        url = reverse("courses:course_outlines", args=[self.course.pk])
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)
        self.assertLessEqual(len(queries), 8)
        self.assertContains(response, "Create Content from Outline", count=12)
        self.assertContains(self.client.get(url, {"page": 2}), "Create Content from Outline", count=1)


class ConcurrentCatalogueTests(TransactionTestCase):
    def test_concurrent_page_reads(self):
        teacher = make_account("reader", Role.TEACHER)
        course = Course.objects.create(code="CS", title="Programming", created_by=teacher)
        url = reverse("courses:course_detail", args=[course.pk])
        append_drafts(course, [
            LectureDraft(title=f"Unit {i:02}", description="Overview", topics=[
                {"title": f"Topic {j}", "description": "Example " * 100} for j in range(10)
            ]) for i in range(60)
        ], missing_only=True)
        clients = [Client() for _ in range(4)]
        for client in clients:
            client.force_login(teacher)
        start = Barrier(len(clients), timeout=15)

        def browse(client):
            try:
                start.wait()
                for page in range(1, 7):
                    response = client.get(url, {"page": page})
                    self.assertContains(response, f"Unit {page * 10 - 1:02}")
                    self.assertContains(response, 'id="topic-', count=100)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            list(pool.map(browse, clients))
