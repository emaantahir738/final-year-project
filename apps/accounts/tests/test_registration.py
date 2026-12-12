from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

from .support import AccountTestCase, PASSWORD, Role, User, UserProfile, make_account, registration_data


class RegistrationTests(AccountTestCase):
    def setUp(self):
        self.url = reverse("accounts:register")

    def test_registration_and_privilege_allowlist(self):
        self.assertContains(self.client.get(self.url), "csrfmiddlewaretoken")
        data = registration_data(role="TEACHER", is_staff="1", is_superuser="1", is_active="0")
        response = self.client.post(self.url, data, follow=True)
        self.assertEqual(response.request["PATH_INFO"], reverse("accounts:login"))
        self.assertTrue(list(response.context["messages"]))
        user = User.objects.get(username="mira")
        self.assertEqual(user.profile.role, Role.STUDENT)
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))

    @override_settings(REGISTRATION_ATTEMPTS=20)
    def test_invalid_inputs_do_not_create_records(self):
        make_account("taken")
        cases = [
            ("username", {"username": "taken"}), ("email", {"email": "TAKEN@example.com"}),
            ("email", {"email": "bad"}), ("password2", {"password2": "mismatch"}),
            ("password2", {"password1": "123", "password2": "123"}),
        ]
        cases.extend((field, {field: ""}) for field in registration_data())
        for field, changes in cases:
            with self.subTest(field=field):
                response = self.client.post(self.url, registration_data(**changes))
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["form"].errors)
                self.assertEqual(User.objects.count(), 1)
                self.assertFalse(UserProfile.objects.exists())

    def test_profile_failure_rolls_back_user(self):
        with patch.object(UserProfile.objects, "create", side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):
                self.client.post(self.url, registration_data())
        self.assertFalse(User.objects.exists())
        self.assertFalse(UserProfile.objects.exists())
