from apps.accounts.management.account import AccountCommand
from apps.accounts.models import UserProfile
from apps.accounts.services import create_profiled_user


class Command(AccountCommand):
    label = "Student"
    help = "Provision a Student account without administrative privileges."

    def save_user(self, user):
        return create_profiled_user(user, UserProfile.Role.STUDENT)
