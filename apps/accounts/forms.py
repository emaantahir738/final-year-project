from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import ModelForm

from .models import UserProfile
from .services import check_email_available, create_profiled_user


class ContactFieldsMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name", "email"):
            self.fields[name].required = True

    def clean_email(self):
        email = self.cleaned_data["email"]
        check_email_available(email, exclude_pk=self.instance.pk)
        return email


class AccountCreationForm(ContactFieldsMixin, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("first_name", "last_name", "username", "email")


class StudentRegistrationForm(AccountCreationForm):
    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            create_profiled_user(user, UserProfile.Role.STUDENT)
        return user


class ProfileEditForm(ContactFieldsMixin, ModelForm):
    class Meta:
        model = get_user_model()
        fields = ("first_name", "last_name", "email")

    @transaction.atomic
    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            try:
                check_email_available(user.email, exclude_pk=user.pk)
            except ValidationError as exc:
                raise ValidationError({"email": exc}) from exc
            user.save(update_fields=self.Meta.fields)
        return user
