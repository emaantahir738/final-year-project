from apps.accounts.forms import ProfileEditForm, StudentRegistrationForm

from .support import AccountTestCase, registration_data


class FormTests(AccountTestCase):
    def test_fields_are_allowlisted(self):
        self.assertEqual(set(StudentRegistrationForm().fields), set(registration_data()))
        self.assertEqual(set(ProfileEditForm().fields), {"first_name", "last_name", "email"})

    def test_whitespace_normalization(self):
        form = StudentRegistrationForm(registration_data(username="  mira ", first_name=" Mira ", email=" mira@example.com "))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["username"], "mira")
        self.assertEqual(form.cleaned_data["first_name"], "Mira")
        self.assertEqual(form.cleaned_data["email"], "mira@example.com")
