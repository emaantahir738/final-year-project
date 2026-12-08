
from django.core.exceptions import PermissionDenied

from apps.accounts.models import UserProfile
from .models import Course


def is_teacher(user):
    if not user.is_authenticated or not user.is_active:
        return False

    if user.is_superuser:
        return True

    profile = getattr(user, "profile", None)

    return (
        profile is not None
        and profile.role == UserProfile.Role.TEACHER
    )


def require_teacher(user):
    if not is_teacher(user):
        raise PermissionDenied(
            "Only teachers can manage courses."
        )


def managed_courses(user):
    require_teacher(user)

    queryset = Course.objects.all()

    if user.is_superuser:
        return queryset

    return queryset.filter(created_by=user)


def require_active_course(course):
    if not course.is_active:
        raise PermissionDenied(
            "Restore this course before modifying it."
        )
