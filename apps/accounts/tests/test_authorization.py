from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from .support import AccountTestCase, PASSWORD, Role, User, UserProfile, make_account, registration_data


class AuthorizationTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = make_account("student", Role.STUDENT)
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.legacy = make_account("legacy", is_staff=True)
        cls.admin = make_account("admin", is_staff=True, is_superuser=True)

    def test_browser_policy_and_private_pages(self):
        login = self.client.get(reverse("accounts:login"))
        self.assertTrue(login.cookies["csrftoken"]["httponly"])
        for user, view in ((self.teacher, "courses:course_list"), (self.student, "accounts:student_dashboard"),
                           (self.admin, "admin:index")):
            with self.subTest(view=view):
                self.client.force_login(user)
                response = self.client.get(reverse(view))
                self.assertEqual(response.status_code, 200)
                self.assertIn("private", response["Cache-Control"])
                self.assertIn("no-store", response["Cache-Control"])
                self.assertIn("camera=()", response["Permissions-Policy"])
                policy = response["Content-Security-Policy"].split("; ")
                self.assertIn("script-src 'self'", policy)
                self.assertIn("script-src-attr 'none'", policy)
                self.assertIn("form-action 'self'", policy)
                self.assertIn("frame-ancestors 'none'", policy)
                self.assertIn("frame-src 'self'", policy)
                self.assertNotContains(response, "onclick=")

    def test_personalized_home_and_dashboard_navigation(self):
        for user, page in [(self.student, "student_dashboard"), (self.teacher, "teacher_dashboard")]:
            user.first_name, user.last_name = "Mira", "Ahmed"
            user.save()
            self.client.force_login(user)
            home = self.client.get(reverse("home"))
            dashboard = self.client.get(reverse("accounts:" + page))
            self.assertContains(home, "Welcome, Mira Ahmed")
            self.assertContains(dashboard, "Welcome, Mira Ahmed")
            self.assertContains(dashboard, f'class="back-link" href="{reverse("home")}"')
            self.assertNotContains(home, 'class="back-link"')

    def test_anonymous_protected_routes(self):
        for name in ("student_dashboard", "teacher_dashboard", "dashboard", "profile", "profile_edit", "password_change"):
            with self.subTest(name=name):
                url = reverse("accounts:" + name)
                self.assertRedirects(self.client.get(url), reverse("accounts:login") + "?next=" + url)
        self.assertEqual(self.client.post(reverse("accounts:logout")).status_code, 302)

    def test_dashboard_authorization_matrix_and_role_navigation(self):
        for user in (self.student, self.teacher, self.legacy, self.admin):
            self.client.force_login(user)
            home = self.client.get(reverse("home"))
            for permitted, name in [(self.student, "student_dashboard"), (self.teacher, "teacher_dashboard")]:
                with self.subTest(user=user.username, dashboard=name):
                    path = reverse("accounts:" + name)
                    response = self.client.get(path)
                    if user == permitted:
                        self.assertContains(response, "Coming Soon")
                        self.assertContains(home, f'href="{path}"')
                    else:
                        self.assertEqual(response.status_code, 403)
                        self.assertNotContains(home, f'href="{path}"')

    def test_ordinary_accounts_denied_admin_and_redirected_from_guest_pages(self):
        for user in (self.student, self.teacher):
            self.client.force_login(user)
            self.assertFalse(user.is_staff or user.is_superuser)
            response = self.client.get(reverse("admin:index"), follow=True)
            self.assertEqual(response.request["PATH_INFO"], reverse("admin:login"))
            for name in ("register", "login"):
                self.assertEqual(self.client.get(reverse("accounts:" + name)).status_code, 302)

    def test_admin_can_manage_role_but_delegated_staff_cannot(self):
        profile = self.student.profile
        url = reverse("admin:accounts_userprofile_change", args=[profile.pk])
        update = {"user": self.student.pk, "role": Role.TEACHER}
        self.legacy.user_permissions.add(Permission.objects.get(codename="change_userprofile"))
        self.client.force_login(self.legacy)
        self.assertEqual(self.client.post(url, update).status_code, 403)
        self.assertEqual(UserProfile.objects.get(pk=profile.pk).role, Role.STUDENT)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(url, update).status_code, 302)
        self.assertEqual(UserProfile.objects.get(pk=profile.pk).role, Role.TEACHER)

    def test_invalid_links_redirect_to_own_dashboard(self):
        for user, page in [(self.student, "student_dashboard"), (self.teacher, "teacher_dashboard")]:
            self.client.force_login(user)
            for path in ("/invalid", "/accounts/not-a-route/", "/courses/missing/link/"):
                with self.subTest(user=user, path=path):
                    self.assertRedirects(self.client.get(path), reverse("accounts:" + page))
            self.assertEqual(self.client.post("/invalid/").status_code, 404)
            self.assertEqual(self.client.get("/invalid/", HTTP_ACCEPT="application/json").status_code, 404)

    def test_missing_resource_and_unsupported_methods(self):
        self.assertEqual(self.client.get("/accounts/not-a-route/").status_code, 404)
        for name in ("register", "login"):
            self.assertEqual(self.client.put(reverse("accounts:" + name)).status_code, 405)
        self.client.force_login(self.student)
        for name in ("profile_edit", "password_change", "logout"):
            self.assertEqual(self.client.put(reverse("accounts:" + name)).status_code, 405)

    def test_admin_add_user_with_inline_teacher_profile(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("admin:auth_user_add"), {
            "username": "new-tutor", "usable_password": "true",
            "password1": PASSWORD, "password2": PASSWORD,
            "profile-TOTAL_FORMS": "1", "profile-INITIAL_FORMS": "0",
            "profile-0-role": Role.TEACHER,
        })
        self.assertEqual(response.status_code, 302)
        tutor = User.objects.get(username="new-tutor")
        self.assertTrue(tutor.check_password(PASSWORD))
        self.assertEqual(tutor.profile.role, Role.TEACHER)
        self.assertFalse(tutor.is_staff or tutor.is_superuser)

    def test_csrf_enforced_for_account_writes(self):
        client = Client(enforce_csrf_checks=True)
        for name in ("register", "login"):
            self.assertEqual(client.post(reverse("accounts:" + name), registration_data()).status_code, 403)
        client.force_login(self.student)
        for name in ("profile_edit", "password_change", "logout"):
            self.assertEqual(client.post(reverse("accounts:" + name)).status_code, 403)
        self.assertIn("_auth_user_id", client.session)
