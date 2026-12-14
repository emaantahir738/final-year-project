from unittest.mock import patch

from django.db import IntegrityError
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Topic


class DuplicationTests(AccountTestCase):
    def setUp(self):
        self.teacher = make_account("tutor", Role.TEACHER)
        self.client.force_login(self.teacher)
        self.source = Course.objects.create(
            code="CS101", title="Programming", description="Basics", created_by=self.teacher,
        )
        self.url = reverse("courses:course_duplicate", args=[self.source.pk])
        self.data = {"code": "CS102", "title": "Programming II", "description": "New term"}

    def test_prefill_and_independent_copy(self):
        self.source.students.add(make_account("enrolled", Role.STUDENT))
        lecture = self.source.lectures.create(title="Loops", number=3, is_verified=True)
        topic = lecture.topics.create(title="While", sequence=2, description="Condition")
        self.source.documents.create(
            uploaded_by=self.teacher, original_filename="notes.pdf", file="notes.pdf",
            total_pages=1, file_hash="a" * 64, file_size=50,
        )
        self.assertContains(self.client.get(reverse("courses:course_list")), self.url)
        form = self.client.get(self.url).context["form"]
        self.assertEqual(form.initial, {
            "code": "CS101-COPY", "title": "Copy of Programming", "description": "Basics",
        })
        self.assertEqual(Course.objects.count(), 1)
        response = self.client.post(self.url, self.data)
        copy = Course.objects.get(code="CS102")
        self.assertRedirects(response, reverse("courses:course_detail", args=[copy.pk]))
        self.assertEqual(copy.created_by, self.teacher)
        self.assertEqual(copy.title, self.data["title"])
        self.assertFalse(copy.documents.exists())
        self.assertFalse(copy.students.exists())
        self.assertEqual(self.source.students.count(), 1)
        copied = copy.lectures.get(number=3)
        self.assertTrue(copied.is_verified)
        self.assertNotEqual(copied.pk, lecture.pk)
        copied_topic = copied.topics.get(sequence=2)
        self.assertEqual(copied_topic.normalized_title, topic.normalized_title)
        self.assertEqual(copied_topic.description, "Condition")
        copied_topic.delete()
        topic.refresh_from_db()

    def test_duplicate_codes_and_length_limit(self):
        self.source.code = "A" * 30
        self.source.save()
        first = self.client.get(self.url).context["form"].initial
        self.assertEqual(len(first["code"]), 30)
        self.assertEqual(self.client.post(self.url, first).status_code, 302)
        self.assertIn("code", self.client.post(self.url, first).context["form"].errors)
        second = self.client.get(self.url).context["form"].initial["code"]
        self.assertEqual(second, "A" * 23 + "-COPY-2")

    def test_access_and_archive(self):
        self.source.is_active = False
        self.source.save()
        self.assertNotContains(self.client.get(reverse("courses:course_list")), self.url)
        for user, status in [(self.teacher, 403), (make_account("other", Role.TEACHER), 404),
                             (make_account("student", Role.STUDENT), 403)]:
            self.client.force_login(user)
            response = self.client.get(self.url)
            if status == 404:
                self.assertRedirects(response, reverse("accounts:teacher_dashboard"))
            else:
                self.assertEqual(response.status_code, status)
            self.assertEqual(self.client.post(self.url, self.data).status_code, status)
        self.assertEqual(Course.objects.count(), 1)

    def test_failure_rolls_back_entire_copy(self):
        lecture = self.source.lectures.create(number=1, title="Loops")
        lecture.topics.create(title="While")
        with patch.object(Topic.objects, "bulk_create", side_effect=IntegrityError):
            response = self.client.post(self.url, self.data)
        self.assertContains(response, "Could not copy")
        self.assertEqual(Course.objects.count(), 1)
