from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import UserProfile


def check_email_available(email, *, exclude_pk=None):
    matches = get_user_model().objects.filter(email__iexact=email).exclude(pk=exclude_pk)
    if matches.exists():
        raise ValidationError("An account already uses this email address.")


@transaction.atomic
def create_profiled_user(user, role):
    """Persist a validated, password-hashed new account and its role together."""
    if get_user_model().objects.filter(username__iexact=user.username).exists():
        raise ValidationError({"username": "An account already uses this username."})
    try:
        check_email_available(user.email)
    except ValidationError as exc:
        raise ValidationError({"email": exc}) from exc
    user.save(force_insert=True)
    UserProfile.objects.create(user=user, role=role)
    return user
