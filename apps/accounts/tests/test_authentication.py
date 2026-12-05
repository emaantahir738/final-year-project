from django.urls import reverse

from .support import AccountTestCase, PASSWORD, Role, User, make_account


class AuthenticationTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = make_account("student", Role.STUDENT)
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.admin = make_account("admin", is_staff=True, is_superuser=True)
        make_account("legacy")
        make_account("inactive", Role.TEACHER, is_active=False)

    def login_post(self, name, password=PASSWORD, **extra):
        return self.client.post(reverse("accounts:login"), {"username": name, "password": password, **extra})

    def test_login_establishes_session_and_routes_by_role(self):
        for user, name in [(self.student, "accounts:student_dashboard"), (self.teacher, "accounts:teacher_dashboard"),
                           (self.admin, "admin:index")]:
            with self.subTest(user=user.username):
                self.client.logout()
                self.assertRedirects(self.login_post(user.username), reverse(name))
                self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))
                self.assertRedirects(self.client.get(reverse("accounts:dashboard")), reverse(name))

    def test_login_failures_are_indistinguishable(self):
        errors = []
        for username, password in [("student", "wrong"), ("absent", PASSWORD), ("inactive", PASSWORD)]:
            response = self.login_post(username, password)
            self.assertEqual(response.status_code, 200)
            errors.append(list(response.context["form"].non_field_errors()))
            self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(errors[0])
        self.assertEqual(errors[0], errors[1])
        self.assertEqual(errors[0], errors[2])

    def test_external_next_is_ignored_and_local_next_is_authorized(self):
        response = self.login_post("student", next="https://outside.example/landing")
        self.assertRedirects(response, reverse("accounts:student_dashboard"))
        self.client.logout()
        teacher_page = reverse("accounts:teacher_dashboard")
        response = self.login_post("student", next=teacher_page)
        self.assertRedirects(response, teacher_page, target_status_code=403)

    def test_login_page_is_not_its_own_destination(self):
        self.client.force_login(self.student)
        url = reverse("accounts:login")
        self.assertRedirects(self.client.get(url, {"next": url}), reverse("accounts:student_dashboard"))

    def test_profileless_user_can_manage_own_profile_but_not_access_dashboard(self):
        self.assertRedirects(self.login_post("legacy"), reverse("accounts:profile"))
        self.assertContains(self.client.get(reverse("accounts:profile")), "Not assigned")
        self.assertEqual(self.client.get(reverse("accounts:teacher_dashboard")).status_code, 403)

    def test_logout_only_on_post_and_protected_pages_require_relogin(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertRedirects(self.client.post(reverse("accounts:logout")), reverse("accounts:login"))
        self.assertNotIn("_auth_user_id", self.client.session)
        profile = reverse("accounts:profile")
        self.assertRedirects(self.client.get(profile), reverse("accounts:login") + "?next=" + profile)

    def test_deactivation_revokes_authenticated_access(self):
        self.client.force_login(self.student)
        User.objects.filter(pk=self.student.pk).update(is_active=False)
        response = self.client.get(reverse("accounts:student_dashboard"), follow=True)
        self.assertEqual(response.request["PATH_INFO"], reverse("accounts:login"))
