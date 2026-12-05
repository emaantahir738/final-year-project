from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.db import IntegrityError

from .support import AccountTestCase, PASSWORD, Role, User, UserProfile, make_account


class TeacherCommandTests(AccountTestCase):
    def provision(self, password=PASSWORD, **changes):
        options = {"username": "teacher", "email": "teacher@example.com",
                   "first_name": "Mira", "last_name": "Ahmed", **changes}
        output = StringIO()
        with patch("apps.accounts.management.commands.create_teacher.getpass", return_value=password):
            try:
                call_command("create_teacher", **options, stdout=output, stderr=output)
            finally:
                self.assertNotIn(password, output.getvalue())

    def test_teacher_is_provisioned_without_admin_privileges(self):
        self.provision()
        user = User.objects.get(username="teacher")
        self.assertEqual(user.profile.role, Role.TEACHER)
        self.assertEqual(user.email, "teacher@example.com")
        self.assertEqual(user.get_full_name(), "Mira Ahmed")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertNotEqual(user.password, PASSWORD)
        self.assertFalse(user.is_superuser or user.is_staff)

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
