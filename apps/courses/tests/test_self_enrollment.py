from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.test import Client
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.enrollments import change_status, enroll_students, join_course
from apps.courses.models import Course, CourseJoinKey


class SelfEnrollmentTests(AccountTestCase):
    key = "Lab-Section-42"

    @classmethod
    def setUpTestData(cls):
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.student = make_account("student", Role.STUDENT)
        cls.other = make_account("other", Role.STUDENT)
        cls.course = Course.objects.create(code="CS101", title="Computing", created_by=cls.teacher)
        cls.key_url = reverse("courses:course_join_key", args=[cls.course.pk])
        cls.roster = reverse("courses:manage_enrollments", args=[cls.course.pk])
        cls.mine = reverse("courses:student_enrollment")

    def save_key(self, key, **settings):
        self.client.force_login(self.teacher)
        page = self.client.post(self.key_url, {"course_id": self.course.join_id, "join_key": key, **settings}, follow=True)
        self.assertContains(page, "Join key saved")
        self.assertNotContains(page, key)
        self.assertIn("no-store", page["Cache-Control"])

    def join(self, key, **fields):
        return self.client.post(self.mine, {"course_id": self.course.join_id, "join_key": key, **fields}, follow=True)

    def test_key_setup_self_enrollment_and_direct_enrollment(self):
        self.client.force_login(self.teacher)
        for url in (reverse("courses:enrollment_management"), self.roster):
            self.assertContains(self.client.get(url), self.key_url)
        self.assertContains(self.client.get(self.key_url), f"Course ID {self.course.join_id}")
        self.assertContains(self.client.post(self.key_url, {"join_key": "short"}), "at least 8")
        self.assertFalse(CourseJoinKey.objects.exists())
        self.save_key(self.key)
        self.assertContains(self.client.get(reverse("courses:enrollment_management")), "Join key enabled")
        encoded = CourseJoinKey.objects.get().key_hash
        self.assertNotEqual(self.key, encoded)
        self.assertTrue(check_password(self.key, encoded))
        self.client.force_login(self.student)
        self.assertContains(self.client.get(self.mine), "Join a course")
        page = self.join(self.key, student=self.other.pk)
        self.assertContains(page, "You joined")
        self.assertContains(page, self.course.title)
        self.assertNotContains(page, encoded)
        self.assertNotContains(page, self.key)
        membership = self.course.enrollments.get()
        self.assertEqual(membership.student, self.student)
        self.assertEqual(membership.enrolled_by, self.student)
        self.assertContains(self.join(self.key), "already enrolled")
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(self.roster), "Joined with key")
        self.assertRedirects(self.client.post(self.roster, {"students": self.other.pk}), self.roster)
        self.assertEqual(self.course.enrollments.get(student=self.other).enrolled_by, self.teacher)

    def test_custom_id_is_unique_and_can_change_without_rotating_the_key(self):
        self.save_key(self.key, course_id="cs101-A", capacity=10)
        self.course.refresh_from_db()
        self.assertEqual(self.course.join_id, "CS101-A")
        other = Course.objects.create(code="CS2", title="Other", created_by=self.teacher)
        response = self.client.post(reverse("courses:course_join_key", args=[other.pk]), {
            "course_id": "cs101-a", "join_key": self.key,
        })
        self.assertContains(response, "already in use")
        self.assertFalse(CourseJoinKey.objects.filter(course=other).exists())
        self.assertRedirects(self.client.post(self.key_url, {
            "course_id": "section-B", "capacity": "10", "join_key": "",
        }), self.key_url)
        self.client.force_login(self.student)
        self.assertContains(self.join(self.key, course_id="CS101-A"), "Check the course ID")
        self.assertContains(self.join(self.key, course_id="section-b"), "You joined")

    def test_ten_seats_reject_eleventh_and_reactivation_until_seat_freed(self):
        self.save_key(self.key, capacity=10)
        students = [make_account(f"seat{i}", Role.STUDENT) for i in range(9)]
        enroll_students(self.teacher, self.course.pk, [s.pk for s in students])
        rejected = self.client.post(self.roster, {"students": [self.student.pk, self.other.pk]})
        self.assertContains(rejected, "Only 1 seat available")
        self.assertEqual(self.course.enrollments.count(), 9)
        self.client.force_login(self.student)
        self.assertContains(self.join(self.key), "You joined")
        self.assertContains(self.join(self.key), "already enrolled")
        self.client.force_login(self.other)
        self.assertContains(self.join(self.key), "This course is full")
        self.assertEqual(self.course.enrollments.count(), 10)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.post(self.roster, {"students": self.other.pk}), "This course is full")
        self.assertContains(self.client.post(self.key_url, {
            "course_id": self.course.join_id, "capacity": 9,
        }), "already 10 active enrollments")
        self.course.refresh_from_db()
        self.assertEqual(self.course.capacity, 10)
        membership = self.course.enrollments.get(student=self.student)
        change_status(self.teacher, self.course.pk, membership.pk, "INACTIVE")
        self.client.force_login(self.other)
        self.assertContains(self.join(self.key), "You joined")
        self.client.force_login(self.teacher)
        status_url = reverse("courses:enrollment_status", args=[self.course.pk, membership.pk])
        self.assertContains(self.client.post(status_url, {"status": "ACTIVE"}, follow=True), "This course is full")
        self.assertEqual(self.course.enrollments.filter(status="ACTIVE").count(), 10)
        self.assertRedirects(self.client.post(self.key_url, {
            "course_id": self.course.join_id, "capacity": "",
        }), self.key_url)
        change_status(self.teacher, self.course.pk, membership.pk, "ACTIVE")
        self.assertEqual(self.course.enrollments.filter(status="ACTIVE").count(), 11)

    def test_direct_only_capacity_and_related_manager(self):
        self.client.force_login(self.teacher)
        self.assertRedirects(self.client.post(self.key_url, {
            "course_id": "Lab_1", "capacity": 1,
        }), self.key_url)
        self.assertFalse(CourseJoinKey.objects.exists())
        self.course.students.add(self.student)
        with self.assertRaisesMessage(ValidationError, "This course is full"), transaction.atomic():
            self.course.students.add(self.other)
        self.assertEqual(self.course.enrollments.count(), 1)

    def test_rotation_disabling_and_wrong_credentials(self):
        self.client.force_login(self.student)
        self.assertContains(self.join(self.key), "Check the course ID")
        self.save_key(self.key)
        self.client.force_login(self.student)
        for key, pk in [(self.key.lower(), self.course.join_id), (self.key, "UNKNOWN-ID")]:
            page = self.join(key, course_id=pk)
            self.assertContains(page, "Check the course ID")
            self.assertNotContains(page, key)
        self.save_key("New-Key-9876")
        self.client.force_login(self.student)
        self.assertContains(self.join(self.key), "Check the course ID")
        self.assertFalse(self.course.enrollments.exists())
        self.assertContains(self.join("New-Key-9876"), "You joined")
        self.client.force_login(self.teacher)
        self.assertRedirects(self.client.post(self.key_url, {"action": "disable"}), self.key_url)
        self.assertFalse(CourseJoinKey.objects.exists())
        self.client.force_login(self.other)
        self.assertContains(self.join("New-Key-9876"), "Check the course ID")
        self.assertEqual(self.course.enrollments.get().student, self.student)

    def test_no_reactivation_or_archived_joins(self):
        self.save_key(self.key)
        enroll_students(self.teacher, self.course.pk, [self.student.pk])
        membership = self.course.enrollments.get()
        change_status(self.teacher, self.course.pk, membership.pk, "INACTIVE")
        self.client.force_login(self.student)
        self.assertContains(self.join(self.key), "Your enrollment is inactive")
        membership.refresh_from_db()
        self.assertEqual(membership.status, "INACTIVE")
        self.assertEqual(membership.enrolled_by, self.teacher)
        self.course.is_active = False
        self.course.save()
        self.client.force_login(self.other)
        self.assertContains(self.join(self.key), "Check the course ID")
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.post(self.key_url, {"join_key": self.key}).status_code, 403)
        self.assertEqual(self.course.enrollments.count(), 1)

    def test_permissions_csrf_and_rate_limit(self):
        self.save_key(self.key)
        self.assertEqual(self.client.post(self.mine, {}).status_code, 403)
        outsider = make_account("outsider", Role.TEACHER)
        for user in (outsider, self.student):
            self.client.force_login(user)
            self.assertIn(self.client.post(self.key_url, {"action": "disable"}).status_code, (403, 404))
        csrf_client = Client(enforce_csrf_checks=True)
        for user, url in [(self.teacher, self.key_url), (self.student, self.mine)]:
            csrf_client.force_login(user)
            self.assertEqual(csrf_client.post(url, {"join_key": self.key}).status_code, 403)
        disabled = make_account("disabled", Role.STUDENT, is_active=False)
        with self.assertRaises(PermissionDenied):
            join_course(disabled, self.course.pk, self.key)
        with patch("apps.accounts.limits.time", return_value=600):
            for _ in range(10):
                self.join("incorrect")
            self.assertContains(self.join(self.key), "Too many join attempts")
        self.assertFalse(self.course.enrollments.exists())
