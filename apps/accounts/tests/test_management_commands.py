from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.db import IntegrityError

from .support import AccountTestCase, PASSWORD, Role, User, UserProfile, make_account


class AccountCommandTests(AccountTestCase):
    def provision(self, password=PASSWORD, command="create_teacher", **changes):
        options = {"username": "teacher", "email": "teacher@example.com",
                   "first_name": "Mira", "last_name": "Ahmed", **changes}
        output = StringIO()
        with patch("apps.accounts.management.account.getpass", return_value=password):
            try:
                call_command(command, **options, stdout=output, stderr=output)
            finally:
                self.assertNotIn(password, output.getvalue())

    @patch("builtins.input", side_effect=AssertionError("Unexpected account detail prompt"))
    @patch("apps.accounts.management.account.getpass", return_value=PASSWORD)
    def test_command_line_flags_only_prompt_for_password(self, password_prompt, detail_prompt):
        for role in ("teacher", "student", "superuser"):
            with self.subTest(role=role):
                username = f"mumtaz_{role}"
                email = f"{role}@example.org"
                password_prompt.reset_mock()
                call_command(
                    f"create_{role}", "--username", username,
                    "--first-name", "Muhammad", "--last-name", "Mumtaz",
                    "--email", email, stdout=StringIO(),
                )
                user = User.objects.get(username=username)
                self.assertEqual(user.get_full_name(), "Muhammad Mumtaz")
                self.assertEqual(user.email, email)
                self.assertEqual(password_prompt.call_count, 2)

    def test_teacher_is_provisioned_without_admin_privileges(self):
        self.provision()
        user = User.objects.get(username="teacher")
        self.assertEqual(user.profile.role, Role.TEACHER)
        self.assertEqual(user.email, "teacher@example.com")
        self.assertEqual(user.get_full_name(), "Mira Ahmed")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertNotEqual(user.password, PASSWORD)
        self.assertFalse(user.is_superuser or user.is_staff)

    def test_student_has_only_student_access(self):
        self.provision(command="create_student", username="student", email="student@example.com")
        user = User.objects.get(username="student")
        self.assertEqual(user.profile.role, Role.STUDENT)
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertTrue(user.check_password(PASSWORD))

    def test_superuser_has_admin_access_without_dashboard_role(self):
        self.provision(command="create_superuser", username="admin", email="admin@example.com")
        user = User.objects.get(username="admin")
        self.assertTrue(user.is_staff and user.is_superuser)
        self.assertFalse(UserProfile.objects.filter(user=user).exists())
        self.assertTrue(user.check_password(PASSWORD))

    def test_invalid_input_never_creates_an_account(self):
        make_account("existing", Role.STUDENT)
        for changes in [{"username": "existing"}, {"email": "EXISTING@example.com"}, {"password": "1234"}]:
            with self.subTest(fields=list(changes)), self.assertRaises(CommandError):
                self.provision(**changes)
            self.assertEqual(User.objects.count(), 1)
            self.assertEqual(UserProfile.objects.count(), 1)

    def test_teacher_profile_failure_rolls_back_user(self):
        with patch.object(UserProfile.objects, "create", side_effect=IntegrityError("fixture failure")):
            with self.assertRaises((CommandError, IntegrityError)):
                self.provision()
        self.assertFalse(User.objects.exists())
        self.assertFalse(UserProfile.objects.exists())
