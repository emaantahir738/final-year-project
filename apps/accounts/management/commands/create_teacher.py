import logging
import warnings
from getpass import GetPassWarning, getpass

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.forms import AccountCreationForm
from apps.accounts.models import UserProfile
from apps.accounts.services import create_profiled_user

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Provision a Teacher account without administrative privileges."

    def add_arguments(self, parser):
        for flag in ("username", "first-name", "last-name", "email"):
            parser.add_argument(f"--{flag}")

    def handle(self, *args, **options):
        data = {}
        try:
            for field in ("username", "first_name", "last_name", "email"):
                value = options[field]
                if value is None:
                    value = input(f"{field.replace('_', ' ').title()}: ")
                data[field] = value
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                data["password1"] = getpass("Password: ")
                data["password2"] = getpass("Confirm password: ")
        except (EOFError, KeyboardInterrupt, GetPassWarning) as exc:
            raise CommandError("Provisioning cancelled; a secure interactive terminal is required.") from exc

        form = AccountCreationForm(data)
        if not form.is_valid():
            details = [f"{field}: {message}" for field, errors in form.errors.items() for message in errors]
            raise CommandError("\n".join(details))
        try:
            user = create_profiled_user(form.save(commit=False), UserProfile.Role.TEACHER)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc
        logger.info("Teacher account created (user_id=%s)", user.pk)
        self.stdout.write(self.style.SUCCESS(f"Teacher account {user.get_username()} created."))
