from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import UserProfile


def role_required(role):
    def decorate(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            profile = getattr(request.user, "profile", None)
            if not profile or profile.role != role:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapped
    return decorate


student_required = role_required(UserProfile.Role.STUDENT)
teacher_required = role_required(UserProfile.Role.TEACHER)
