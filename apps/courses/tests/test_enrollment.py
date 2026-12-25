from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.enrollments import change_status, enroll_students
from apps.courses.models import Course, CourseEnrollment, MCQ
from apps.quizzes.services import generate_quiz, submit_answer


class EnrollmentTests(AccountTestCase):
    def test_counts_are_per_course_and_only_include_students(self):
        teacher = make_account("teacher", Role.TEACHER)
        first = make_account("first", Role.STUDENT)
        second = make_account("second", Role.STUDENT)
        course = Course.objects.create(code="CS1", title="Intro", created_by=teacher)
        Course.objects.create(code="CS2", title="Advanced", created_by=teacher)
        course.students.add(first, second, teacher)
        course.students.add(first)
        self.assertEqual(course.students.count(), 2)
        self.client.force_login(teacher)
        response = self.client.get(reverse("courses:enrollment_management"))
        self.assertContains(response, "Enrollment")
        self.assertContains(response, '<td class="text-center">2/Unlimited</td>', html=True)
        self.assertContains(response, '<td class="text-center">0/Unlimited</td>', html=True)
        course.students.remove(first)
        response = self.client.get(reverse("courses:enrollment_management"))
        self.assertContains(response, '<td class="text-center">1/Unlimited</td>', html=True)


class EnrollmentManagementTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.other_teacher = make_account("other-teacher", Role.TEACHER)
        cls.first = make_account("s001", Role.STUDENT, first_name="Mira", last_name="Khan")
        cls.second = make_account("s002", Role.STUDENT)
        cls.disabled = make_account("disabled", Role.STUDENT, is_active=False)
        cls.legacy = make_account("legacy")
        cls.course = Course.objects.create(code="CS1", title="Introduction", created_by=cls.teacher)
        cls.other_course = Course.objects.create(code="CS2", title="Advanced", created_by=cls.other_teacher)
        cls.management = reverse("courses:enrollment_management")
        cls.manage = reverse("courses:manage_enrollments", args=[cls.course.pk])
        cls.add = cls.manage + "?tab=add"
        cls.my_courses = reverse("courses:my_courses")
        cls.dashboard = reverse("accounts:student_dashboard")
        cls.configure = reverse("quizzes:configure")
        cls.lecture = cls.course.lectures.create(number=1, title="Algorithms", is_verified=True)
        for n in (1, 2):
            cls.lecture.mcqs.create(
                source=MCQ.Source.LECTURE, slot=n, fingerprint=f"prompt{n}", question=f"Question {n}",
                option_a="One", option_b="Two", option_c="Three", option_d="Four",
                correct_answer="A", explanation="Review this explanation", is_approved=(n == 1),
            )

    def setUp(self):
        self.client.force_login(self.teacher)

    def enroll(self, *students):
        return self.client.post(self.add, {"students": [student.pk for student in students]})

    def status_url(self, enrollment, course=None):
        return reverse("courses:enrollment_status", args=[(course or self.course).pk, enrollment.pk])

    def test_single_enrollment_and_teacher_navigation(self):
        dashboard = self.client.get(reverse("accounts:teacher_dashboard"))
        modules = dashboard.context["modules"]
        self.assertEqual(modules[modules.index("MCQs Management") + 1], "Enrollment Management")
        self.assertContains(dashboard, f'href="{self.management}">Enrollment Management</a>', count=1)
        self.assertNotContains(self.client.get(reverse("courses:course_list")), "Enrollment")
        detail = reverse("courses:course_detail", args=[self.course.pk])
        self.assertNotContains(self.client.get(detail), self.manage)
        page = self.client.get(self.management)
        self.assertContains(page, f'href="{self.manage}"')
        self.assertContains(page, f'href="{self.add}"')
        roster = self.client.get(self.manage)
        self.assertContains(roster, f'href="{self.management}"')
        self.assertContains(roster, "No students are enrolled")
        self.assertRedirects(self.enroll(self.first), self.manage)
        enrollment = self.course.enrollments.get()
        self.assertEqual(enrollment.student, self.first)
        self.assertEqual(enrollment.enrolled_by, self.teacher)
        self.assertEqual(enrollment.status, CourseEnrollment.Status.ACTIVE)
        self.assertIsNotNone(enrollment.enrolled_at)
        self.assertIsNotNone(enrollment.updated_at)
        self.assertEqual(self.first.enrolled_courses.get(), self.course)
        self.assertContains(self.client.get(self.manage), "1/Unlimited enrolled")
        self.assertNotContains(self.client.get(self.add), self.first.email)

    def test_management_search_access_and_archived_courses(self):
        archived = Course.objects.create(code="CS3", title="Networks", created_by=self.teacher, is_active=False)
        roster = reverse("courses:manage_enrollments", args=[archived.pk])
        page = self.client.get(self.management)
        self.assertNotContains(page, self.other_course.title)
        self.assertContains(page, f'href="{roster}"')
        self.assertNotContains(page, roster + "?tab=add")
        results = self.client.get(self.management, {"q": "cs1 intro"})
        self.assertContains(results, self.manage)
        self.assertNotContains(results, roster)
        self.assertContains(self.client.get(self.management, {"q": "missing"}), "No courses match")
        self.client.force_login(self.first)
        self.assertNotContains(self.client.get(self.dashboard), "Enrollment Management")
        self.assertEqual(self.client.get(self.management).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.management), reverse("accounts:login") + "?next=" + self.management)

    def test_management_pagination_keeps_search(self):
        Course.objects.bulk_create([
            Course(code=f"LAB{i:02}", title="Lab course", created_by=self.teacher) for i in range(21)
        ])
        page = self.client.get(self.management, {"q": "LAB"})
        self.assertContains(page, "?q=LAB&amp;page=2")
        self.assertNotContains(page, "LAB20")
        second = self.client.get(self.management, {"q": "LAB", "page": 2})
        self.assertContains(second, "LAB20")
        self.assertNotContains(second, "LAB00")

    def test_search_bulk_enroll_and_filter_roster(self):
        for term in ["mira khan", "S001", self.first.email]:
            with self.subTest(term=term):
                results = self.client.get(self.manage, {"tab": "add", "q": term})
                self.assertContains(results, self.first.email)
                self.assertNotContains(results, self.second.email)
        response = self.client.get(self.add)
        for invalid in (self.disabled, self.other_teacher, self.legacy):
            self.assertNotContains(response, invalid.email)
        self.assertRedirects(self.enroll(self.first, self.second), self.manage)
        self.assertContains(self.client.get(self.manage), "2/Unlimited enrolled")
        enrollment = self.course.enrollments.get(student=self.first)
        self.client.post(self.status_url(enrollment), {"status": "INACTIVE"})
        inactive = self.client.get(self.manage, {"status": "INACTIVE", "q": "Khan"})
        self.assertContains(inactive, self.first.email)
        self.assertNotContains(inactive, self.second.email)
        self.assertContains(inactive, "1/Unlimited enrolled")
        active = self.client.get(self.manage, {"status": "ACTIVE"})
        self.assertContains(active, self.second.email)
        self.assertNotContains(active, self.first.email)
        self.assertContains(self.client.get(reverse("courses:enrollment_management")), '<td class="text-center">1/Unlimited</td>', html=True)

    def test_duplicates_are_blocked_in_service_and_database(self):
        self.enroll(self.first)
        self.assertContains(self.enroll(self.second, self.second), "Select each student only once")
        response = self.enroll(self.first, self.second)
        self.assertContains(response, "already has an enrollment")
        self.assertEqual(self.course.enrollments.count(), 1)
        with self.assertRaises(ValidationError):
            enroll_students(self.teacher, self.course.pk, [self.second.pk, self.second.pk])
        with self.assertRaises(IntegrityError), transaction.atomic():
            CourseEnrollment.objects.create(course=self.course, student=self.first, enrolled_by=self.teacher)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.course.enrollments.update(status="unexpected")

    def test_invalid_accounts_reject_entire_batch(self):
        for invalid in [self.teacher, self.disabled, self.legacy]:
            with self.subTest(student=invalid):
                response = self.enroll(self.first, invalid)
                self.assertContains(response, "Only active student accounts")
                with self.assertRaises(ValidationError):
                    enroll_students(self.teacher, self.course.pk, [invalid.pk, self.first.pk])
                with self.assertRaises(ValidationError):
                    CourseEnrollment.objects.create(course=self.course, student=invalid, enrolled_by=self.teacher)
        self.assertContains(self.enroll(), "Select at least one student")
        self.assertTrue(self.client.post(self.add, {"students": "missing"}).context["form"].errors)
        self.assertFalse(CourseEnrollment.objects.exists())

    def test_selection_pagination_preserves_search_and_tab(self):
        for number in range(16):
            make_account(f"candidate{number:02}", Role.STUDENT)
        response = self.client.get(self.manage, {"tab": "add", "q": "candidate"})
        self.assertContains(response, "?tab=add&amp;q=candidate&amp;page=2")
        self.assertNotContains(response, "candidate15")
        response = self.client.get(self.manage, {"tab": "add", "q": "candidate", "page": 2})
        self.assertContains(response, "candidate15")
        self.assertNotContains(response, self.first.email)

    def test_empty_student_page_and_admin_link(self):
        self.client.force_login(self.first)
        self.assertContains(self.client.get(self.my_courses), "no courses to display")
        self.assertContains(self.client.get(self.dashboard), "0 active courses")
        admin = make_account("admin", is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        response = self.client.get(reverse("admin:courses_course_change", args=[self.course.pk]))
        self.assertContains(response, self.manage)
        self.assertNotContains(response, 'name="students"')

    def test_status_changes_are_explicit_and_preserve_audit_fields(self):
        self.enroll(self.first)
        enrollment = self.course.enrollments.get()
        url = self.status_url(enrollment)
        started = enrollment.enrolled_at
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertContains(self.client.post(url, {"status": "DELETE"}, follow=True), "valid enrollment status")
        self.assertRedirects(self.client.post(url, {"status": "INACTIVE"}), self.manage)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.status, "INACTIVE")
        self.assertGreaterEqual(enrollment.updated_at, started)
        self.assertContains(self.enroll(self.first), "already has an enrollment")
        self.assertRedirects(self.client.post(url, {"status": "ACTIVE"}), self.manage)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.status, "ACTIVE")
        self.assertEqual(enrollment.enrolled_at, started)
        self.assertEqual(enrollment.enrolled_by, self.teacher)
        self.assertEqual(self.course.enrollments.count(), 1)

    def test_disabled_students_cannot_be_reactivated(self):
        self.enroll(self.first)
        enrollment = self.course.enrollments.get()
        change_status(self.teacher, self.course.pk, enrollment.pk, "INACTIVE")
        self.first.is_active = False
        self.first.save()
        with self.assertRaises(ValidationError):
            change_status(self.teacher, self.course.pk, enrollment.pk, "ACTIVE")
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.status, "INACTIVE")

    def test_unauthorized_teachers_students_and_anonymous_requests(self):
        self.enroll(self.first)
        enrollment = self.course.enrollments.get()
        url = self.status_url(enrollment)
        self.assertEqual(self.client.get(self.my_courses).status_code, 403)
        for user in (self.second, self.first, self.other_teacher, self.legacy):
            self.client.force_login(user)
            self.assertIn(self.client.get(self.add, HTTP_ACCEPT="application/json").status_code, (403, 404))
            self.assertIn(self.enroll(self.second).status_code, (403, 404))
            self.assertEqual(self.client.post(url, {"status": "INACTIVE"}).status_code, 403)
            with self.assertRaises(PermissionDenied):
                enroll_students(user, self.course.pk, [self.second.pk])
        forged = self.status_url(enrollment, self.other_course)
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.post(forged, {"status": "INACTIVE"}).status_code, 403)
        self.client.logout()
        for page in (self.my_courses, self.manage):
            self.assertRedirects(self.client.get(page), reverse("accounts:login") + "?next=" + page)
        self.assertEqual(self.enroll(self.second).status_code, 302)
        self.assertEqual(CourseEnrollment.objects.get().status, "ACTIVE")

    def test_csrf_and_archived_course_protection(self):
        self.enroll(self.first)
        enrollment = self.course.enrollments.get()
        url = self.status_url(enrollment)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.teacher)
        self.assertEqual(client.post(self.add, {"students": self.second.pk}).status_code, 403)
        self.assertEqual(client.post(url, {"status": "INACTIVE"}).status_code, 403)
        self.course.is_active = False
        self.course.save()
        self.assertContains(self.client.get(self.manage), "This course is archived")
        self.assertEqual(self.enroll(self.second).status_code, 403)
        self.assertEqual(self.client.post(url, {"status": "INACTIVE"}).status_code, 403)
        self.client.force_login(self.first)
        self.assertNotContains(self.client.get(self.my_courses), self.course.title)
        history = self.client.get(reverse("courses:student_enrollment"))
        self.assertContains(history, self.course.title)
        self.assertContains(history, "This course is archived")
        self.assertNotContains(self.client.get(self.configure), self.course.title)

    def test_my_courses_isolation_counts_and_quiz_selection(self):
        self.enroll(self.first)
        enroll_students(self.other_teacher, self.other_course.pk, [self.second.pk])
        self.client.force_login(self.first)
        dashboard = self.client.get(self.dashboard)
        self.assertContains(dashboard, self.my_courses)
        self.assertContains(dashboard, "1 active course")
        page = self.client.get(self.my_courses, {"student": self.second.pk})
        for text in ["Course Code", "Course Title", "Status", "Actions", "CS1", self.course.title,
                     "Active enrollment", "1 approved MCQ", "1 lecture", "View Lectures",
                     reverse("courses:student_lectures", args=[self.course.pk]),
                     f"{self.configure}?course={self.course.pk}", "Take Quizzes",
                     f"{reverse('quizzes:history')}?course={self.course.pk}", "Quizzes History"]:
            self.assertContains(page, text)
        self.assertNotContains(page, self.other_course.title)
        self.assertNotContains(page, "popovertarget")
        self.assertNotContains(page, self.lecture.title)
        self.assertNotContains(page, self.second.email)
        self.assertContains(self.client.get(self.configure), self.lecture.title)
        self.client.force_login(self.second)
        page = self.client.get(self.my_courses)
        self.assertContains(page, self.other_course.title)
        self.assertNotContains(page, self.course.title)
        self.assertContains(page, "0 lectures")
        self.assertContains(page, "disabled>Take Quizzes")
        self.assertNotContains(page, f"{self.configure}?course={self.other_course.pk}")
        self.assertNotContains(self.client.get(self.configure), self.lecture.title)
        with self.assertRaises(PermissionDenied):
            generate_quiz(self.second, self.course, 1)

    def test_enrollment_history_lists_courses_without_active_course_actions(self):
        self.enroll(self.first)
        enroll_students(self.other_teacher, self.other_course.pk, [self.first.pk])
        self.client.force_login(self.first)
        page = self.client.get(reverse("courses:student_enrollment"))
        self.assertContains(page, "Enrollment history")
        self.assertContains(page, "<table", count=1)
        for course in [self.course, self.other_course]:
            self.assertContains(page, f'<tr id="course-{course.pk}">', count=1)
            self.assertContains(page, course.title)
        for action in ["View Lectures", "Take Quizzes", "Quizzes History"]:
            self.assertNotContains(page, action)

    def test_deactivation_blocks_new_and_pending_quizzes_but_keeps_results(self):
        self.enroll(self.first)
        enrollment = self.course.enrollments.get()
        completed = generate_quiz(self.first, self.course, 1)
        submit_answer(self.first, completed.pk, completed.questions.get().pk, "A")
        pending = generate_quiz(self.first, self.course, 1)
        self.client.post(self.status_url(enrollment), {"status": "INACTIVE"})
        self.client.force_login(self.first)
        page = self.client.get(reverse("courses:student_enrollment"))
        self.assertContains(page, "Inactive enrollment")
        self.assertNotContains(self.client.get(self.my_courses), "Inactive enrollment")
        self.assertNotContains(self.client.get(self.my_courses), "Join a course")
        self.assertNotContains(page, "Take Quizzes")
        self.assertNotContains(self.client.get(self.configure), self.course.title)
        forged = self.client.post(self.configure, {
            "course": self.course.pk, "scope": "course", "source": "both", "count": 1,
        })
        self.assertIn("course", forged.context["form"].errors)
        with self.assertRaises(PermissionDenied):
            generate_quiz(self.first, self.course, 1)
        with self.assertRaises(PermissionDenied):
            submit_answer(self.first, pending.pk, pending.questions.get().pk, "A")
        attempt = reverse("quizzes:attempt", args=[pending.pk])
        self.assertEqual(self.client.get(attempt).status_code, 403)
        self.assertEqual(self.first.quiz_attempts.count(), 2)
        history = self.client.get(reverse("quizzes:history"))
        self.assertNotContains(history, "Resume quiz")
        results = reverse("quizzes:results", args=[completed.pk])
        self.assertContains(history, results)
        self.assertContains(self.client.get(results), "Final score 1/1")
        change_status(self.teacher, self.course.pk, enrollment.pk, "ACTIVE")
        self.assertContains(self.client.get(attempt), "Question 1")
        self.assertContains(self.client.get(self.my_courses), f"{self.configure}?course={self.course.pk}")
