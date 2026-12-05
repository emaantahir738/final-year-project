from django.contrib.auth import authenticate
from django.urls import reverse

from .support import AccountTestCase, NEW_PASSWORD, PASSWORD, Role, make_account


class ProfileTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = make_account("student", Role.STUDENT)
        cls.teacher = make_account("teacher", Role.TEACHER)

    def setUp(self):
        self.client.force_login(self.student)

    def test_only_own_permitted_fields_are_updated_and_output_is_escaped(self):
        self.assertContains(self.client.get(reverse("accounts:profile")), self.student.email)
        response = self.client.post(reverse("accounts:profile_edit"), {
            "first_name": "<b>Mira</b>", "last_name": "Ahmed", "email": "mira@example.com",
            "id": self.teacher.pk, "user": self.teacher.pk, "username": "new-name",
            "role": Role.TEACHER, "is_staff": True, "is_superuser": True, "password": "wrong",
            "is_active": False, "date_joined": "2000-01-01",
        }, follow=True)
        original_date = self.student.date_joined
        self.student.refresh_from_db()
        self.teacher.refresh_from_db()
        self.assertEqual(self.student.first_name, "<b>Mira</b>")
        self.assertEqual(self.student.last_name, "Ahmed")
        self.assertEqual(self.student.email, "mira@example.com")
        self.assertEqual(self.student.date_joined, original_date)
        self.assertEqual(self.student.username, "student")
        self.assertEqual(self.student.profile.role, Role.STUDENT)
        self.assertTrue(self.student.is_active and self.student.check_password(PASSWORD))
        self.assertFalse(self.student.is_staff or self.student.is_superuser)
        self.assertEqual(self.teacher.email, "teacher@example.com")
        self.assertEqual(self.teacher.first_name, "")
        self.assertContains(response, "&lt;b&gt;Mira&lt;/b&gt;")
        self.assertNotContains(response, "<b>Mira</b>")
        self.assertTrue(list(response.context["messages"]))

    def test_email_rejects_duplicate_but_accepts_own_address(self):
        url = reverse("accounts:profile_edit")
        data = {"first_name": "Mira", "last_name": "Ahmed", "email": "TEACHER@example.com"}
        response = self.client.post(url, data)
        self.assertIn("email", response.context["form"].errors)
        self.student.refresh_from_db()
        self.assertEqual(self.student.email, "student@example.com")
        data["email"] = self.student.email.upper()
        self.assertEqual(self.client.post(url, data).status_code, 302)

    def test_password_change_updates_hash_and_preserves_session(self):
        response = self.client.post(reverse("accounts:password_change"), {
            "old_password": PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD,
        }, follow=True)
        self.assertTrue(list(response.context["messages"]))
        self.assertIsNone(authenticate(username="student", password=PASSWORD))
        self.assertEqual(authenticate(username="student", password=NEW_PASSWORD), self.student)
        self.assertContains(self.client.get(reverse("accounts:profile")), self.student.email)

    def test_invalid_password_changes_leave_existing_password(self):
        for old, new, confirm, field in [
            ("wrong", NEW_PASSWORD, NEW_PASSWORD, "old_password"),
            (PASSWORD, NEW_PASSWORD, "mismatch", "new_password2"),
            (PASSWORD, "1234", "1234", "new_password2"),
        ]:
            with self.subTest(field=field):
                response = self.client.post(reverse("accounts:password_change"), {
                    "old_password": old, "new_password1": new, "new_password2": confirm,
                })
                self.assertIn(field, response.context["form"].errors)
                self.student.refresh_from_db()
                self.assertTrue(self.student.check_password(PASSWORD))
