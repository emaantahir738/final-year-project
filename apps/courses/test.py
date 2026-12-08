from django.test import TestCase
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.courses.models import Course


User = get_user_model()


class CourseModelTests(TestCase):

    def setUp(self):

        self.admin = User.objects.create_user(
            username="testadmin",
            email="testadmin@example.com",
            password="TestPassword123!"
        )

        self.course = Course.objects.create(
            code="CS201",
            title="Introduction to Programming",
            description="Test course for PDF ingestion",
            created_by=self.admin,
            is_active=True
        )

    def test_course_creation(self):

        self.assertIsNotNone(self.course.pk)

        self.assertEqual(
            Course.objects.count(),
            1
        )

    def test_course_code(self):

        self.assertEqual(
            self.course.code,
            "CS201"
        )

    def test_course_title(self):

        self.assertEqual(
            self.course.title,
            "Introduction to Programming"
        )

    def test_course_description(self):

        self.assertEqual(
            self.course.description,
            "Test course for PDF ingestion"
        )

    def test_course_creator(self):

        self.assertEqual(
            self.course.created_by,
            self.admin
        )

    def test_course_active_status(self):

        self.assertTrue(
            self.course.is_active
        )

    def test_course_string_representation(self):

        self.assertEqual(
            str(self.course),
            "CS201 - Introduction to Programming"
        )

    def test_duplicate_course_code(self):

        with self.assertRaises(IntegrityError):

            with transaction.atomic():

                Course.objects.create(
                    code="CS201",
                    title="Duplicate Course",
                    description="Duplicate course test",
                    created_by=self.admin,
                    is_active=True
                )

    def test_course_deactivation(self):

        self.course.is_active = False

        self.course.save()

        self.course.refresh_from_db()

        self.assertFalse(
            self.course.is_active
        )