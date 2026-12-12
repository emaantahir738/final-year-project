from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course


class EnrollmentTests(AccountTestCase):
    def test_counts_are_per_course_and_only_include_students(self):
        teacher = make_account("teacher", Role.TEACHER)
        first = make_account("first", Role.STUDENT)
        second = make_account("second", Role.STUDENT)
        course = Course.objects.create(code="CS1", title="Intro", created_by=teacher)
        Course.objects.create(code="CS2", title="Advanced", created_by=teacher)
        course.students.add(first, second, teacher)
        course.students.add(first)
        self.client.force_login(teacher)
        response = self.client.get(reverse("courses:course_list"))
        self.assertContains(response, "Enrollment")
        self.assertContains(response, '<td class="text-center">2</td>', html=True)
        self.assertContains(response, '<td class="text-center">0</td>', html=True)
        course.students.remove(first)
        response = self.client.get(reverse("courses:course_list"))
        self.assertContains(response, '<td class="text-center">1</td>', html=True)
