from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.courses.forms import parse_catalogue_csv
from apps.courses.models import Course, Lecture, Topic
from apps.courses.services import import_catalogue, set_course_active


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CatalogueTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="teacher", password="SafePass123!")
        self.teacher = user
        UserProfile.objects.create(user=user, role=UserProfile.Role.TEACHER)
        self.course = Course.objects.create(code=" demo101 ", title="Demo course")

    def test_code_normalization_and_active_switch(self):
        self.assertEqual(self.course.code, "DEMO101")
        another = Course.objects.create(code="DEMO102", title="Another")
        set_course_active(self.course.pk, True)
        set_course_active(another.pk, True)
        self.course.refresh_from_db()
        another.refresh_from_db()
        self.assertFalse(self.course.active)
        self.assertTrue(another.active)
        with self.assertRaises(IntegrityError):
            with self.atomic():
                Course.objects.filter(pk=self.course.pk).update(active=True)

    @staticmethod
    def atomic():
        from django.db import transaction
        return transaction.atomic()

    def test_catalogue_import_and_exact_duplicate(self):
        csv_data = (
            "lecture_number,lecture_title,topic_name,topic_slug,keywords\n"
            "1,Data Structures,Stack,stack,LIFO; push; pop\n"
            "1,Data Structures,Queue,queue,FIFO; enqueue; dequeue\n"
        ).encode()
        uploaded = SimpleUploadedFile("catalogue.csv", csv_data)
        counts = import_catalogue(uploaded, self.course, self.teacher)
        self.assertEqual(counts, (1, 2))
        stack = Topic.objects.get(slug="stack")
        self.assertEqual(stack.keywords, ["LIFO", "push", "pop"])
        self.assertEqual(import_catalogue(SimpleUploadedFile("same.csv", csv_data), self.course, self.teacher), (1, 2))
        self.assertEqual(Topic.objects.count(), 2)

    def test_invalid_csv_rows_do_not_create_partial_records(self):
        valid_then_invalid = (
            "lecture_number,lecture_title,topic_name,topic_slug,keywords\n"
            "1,Data Structures,Stack,stack,LIFO;push\n"
            "0,Invalid,Topic,topic,keyword\n"
        ).encode()
        with self.assertRaises(ValidationError):
            import_catalogue(SimpleUploadedFile("bad.csv", valid_then_invalid), self.course, self.teacher)
        self.assertEqual(Lecture.objects.count(), 0)
        self.assertEqual(Topic.objects.count(), 0)

    def test_csv_bom_and_existing_conflicts(self):
        contents = (
            "\ufefflecture_number,lecture_title,topic_name,topic_slug,keywords\n"
            "2,Searching,Binary Search,binary-search,sorted; midpoint\n"
        ).encode("utf-8")
        lecture_data, topic_data = parse_catalogue_csv(
            SimpleUploadedFile("bom.csv", contents), self.course
        )
        self.assertEqual(lecture_data, {2: "Searching"})
        self.assertIn((2, "binary-search"), topic_data)
        Lecture.objects.create(course=self.course, number=2, title="Different")
        with self.assertRaises(ValidationError):
            parse_catalogue_csv(SimpleUploadedFile("bom.csv", contents), self.course)

    def test_student_cannot_manage_catalogue(self):
        student = get_user_model().objects.create_user(username="student", password="SafePass123!")
        UserProfile.objects.create(user=student, role=UserProfile.Role.STUDENT)
        self.client.force_login(student)
        response = self.client.get("/teacher/courses/")
        self.assertEqual(response.status_code, 403)

    def test_teacher_management_pages_render(self):
        self.client.force_login(self.teacher)
        for route in (
            "courses:course_list",
            "courses:lecture_list",
            "courses:topic_list",
            "courses:catalogue_import",
            "courses:document_list",
            "courses:student_catalogue",
        ):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200, route)

    def test_teacher_can_manage_course_lecture_topic_and_import_csv(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("courses:course_create"), {"code": "new101", "title": "New course"}
        )
        self.assertEqual(response.status_code, 302)
        course = Course.objects.get(code="NEW101")
        self.client.post(reverse("courses:course_activate", args=(course.pk,)))
        self.assertTrue(Course.objects.get(pk=course.pk).active)
        response = self.client.post(
            reverse("courses:lecture_create"),
            {"course": course.pk, "number": 1, "title": "Data Structures"},
        )
        self.assertEqual(response.status_code, 302)
        lecture = Lecture.objects.get(course=course)
        response = self.client.post(
            reverse("courses:topic_create"),
            {
                "lecture": lecture.pk,
                "name": "Stack",
                "slug": "stack",
                "keyword_text": "LIFO; push; pop",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Topic.objects.get(lecture=lecture).keywords, ["LIFO", "push", "pop"])
        csv_data = (
            "lecture_number,lecture_title,topic_name,topic_slug,keywords\n"
            "1,Data Structures,Stack,stack,LIFO;push;pop\n"
        )
        response = self.client.post(
            reverse("courses:catalogue_import"),
            {
                "course": course.pk,
                "csv_file": SimpleUploadedFile("catalogue.csv", csv_data.encode()),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Lecture.objects.filter(course=course).count(), 1)
