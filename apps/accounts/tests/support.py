from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.accounts.models import UserProfile

PASSWORD = "Cobalt!Mountain705"
NEW_PASSWORD = "Another!Forest796"
User = get_user_model()
Role = UserProfile.Role


def registration_data(**changes):
    return {
        "username": "mira", "first_name": "Mira", "last_name": "Ahmed",
        "email": "mira@example.com", "password1": PASSWORD, "password2": PASSWORD,
        **changes,
    }


def make_account(username, role=None, **extra):
    user = User.objects.create_user(username, f"{username}@example.com", PASSWORD, **extra)
    if role is not None:
        UserProfile.objects.create(user=user, role=role)
    return user


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AccountTestCase(TestCase):
    """Use a fast test-only hasher in the isolated database."""

    def run(self, result=None):
        with override_settings(CACHES={"default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": self.id(),
        }}):
            return super().run(result)
