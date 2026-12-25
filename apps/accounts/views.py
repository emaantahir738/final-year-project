from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from apps.courses.enrollments import available_courses
from apps.quizzes.services import dashboard_summary
from .decorators import student_required, teacher_required
from .forms import ProfileEditForm, StudentRegistrationForm
from .models import UserProfile


def dashboard_name(user):
    profile = getattr(user, "profile", None)
    if profile:
        if profile.role == UserProfile.Role.STUDENT:
            return "accounts:student_dashboard"
        if profile.role == UserProfile.Role.TEACHER:
            return "accounts:teacher_dashboard"
    if user.is_superuser:
        return "admin:index"
    # Legacy users can manage their own details, but receive no application role.
    return "accounts:profile"


@require_GET
def home(request):
    return render(request, "home.html")


@sensitive_post_parameters("password1", "password2")
@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("accounts:dashboard")
    form = StudentRegistrationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Your student account is ready. You can now log in.")
            return redirect("accounts:login")
    return render(request, "accounts/register.html", {"form": form})


class AccountLoginView(LoginView):
    template_name = "accounts/login.html"
    http_method_names = ["get", "post"]
    redirect_authenticated_user = True

    def get_redirect_url(self):
        destination = super().get_redirect_url()
        if urlsplit(destination).path == self.request.path:
            return ""
        return destination

    def get_default_redirect_url(self):
        return reverse(dashboard_name(self.request.user))


@require_POST
@login_required
def sign_out(request):
    logout(request)
    return redirect("accounts:login")


@login_required
@require_GET
def dashboard(request):
    return redirect(dashboard_name(request.user))


@student_required
@require_GET
def student_dashboard(request):
    modules = ("My Active Courses", "Enrollment", "Discussion Forum", "Practice Quizzes", "Performance Analytics", "Weak Topics",
               "Exam Topic Priorities", "Study Recommendations")
    return render(request, "accounts/student_dashboard.html", {
        "modules": modules, "quizzes": dashboard_summary(request.user),
        "active_course_count": available_courses(request.user).count(),
    })



@teacher_required
@require_GET
def teacher_dashboard(request):
    modules = (
        "Course Management",
        "Course Material Management",
        "MCQs Management",
        "Enrollment Management",
        "Discussion Forum",
        "Student Performance",
        "Feedback Moderation",
        "Past-Paper Analysis",
    )

    return render(
        request,
        "accounts/teacher_dashboard.html",
        {
            "modules": modules,
            "course_management_url": reverse("courses:course_list"),
        },
    )



@never_cache
@login_required
@require_GET
def profile(request):
    return render(request, "accounts/profile.html")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def profile_edit(request):
    form = ProfileEditForm(request.POST if request.method == "POST" else None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Your profile has been updated.")
            return redirect("accounts:profile")
    return render(request, "accounts/profile_edit.html", {"form": form})


class AccountPasswordChangeView(SuccessMessageMixin, PasswordChangeView):
    http_method_names = ["get", "post"]
    template_name = "accounts/password_change.html"
    success_message = "Your password has been changed."
    success_url = reverse_lazy("accounts:profile")
