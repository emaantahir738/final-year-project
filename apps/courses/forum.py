import re

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.accounts.models import UserProfile
from .enrollments import available_courses
from .models import Course, ForumComment
from .permissions import require_active_course


class ForumForm(forms.Form):
    body = forms.CharField(
        max_length=4000,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )

    def clean_body(self):
        body = self.cleaned_data["body"]
        if re.search(r"(?<!\w)(?:@\w|#[^\W\d])", body):
            raise forms.ValidationError("Please remove mentions and tags before posting.")
        return body


def forum_courses(user):
    role = getattr(getattr(user, "profile", None), "role", None)
    if role == UserProfile.Role.STUDENT:
        return available_courses(user)
    if role == UserProfile.Role.TEACHER:
        return Course.objects.filter(created_by=user)
    raise PermissionDenied


@transaction.atomic
def save_post(user, course, question, body):
    # Recheck access under the course lock used by enrollment and archive changes.
    course = get_object_or_404(forum_courses(user).select_for_update(), pk=course.pk)
    require_active_course(course)
    if question:
        comment = question.comments.create(author=user, body=body)
        return f"comment-{comment.pk}"
    post = course.forum_questions.create(author=user, body=body)
    return f"question-{post.pk}"


def own_message(user, course, target):
    require_active_course(course)
    kind, _, pk = target.partition("-")
    if not pk.isdecimal() or len(pk) > 19:
        raise Http404
    if kind == "question" and user.profile.role == UserProfile.Role.STUDENT:
        messages = course.forum_questions
    elif kind == "comment":
        messages = ForumComment.objects.filter(question__course=course)
    else:
        raise Http404
    return get_object_or_404(messages, pk=pk, author=user)


@transaction.atomic
def save_edit(user, course, target, body):
    course = get_object_or_404(forum_courses(user).select_for_update(), pk=course.pk)
    entry = own_message(user, course, target)
    if entry.body != body:
        entry.body = body
        entry.edited_at = timezone.now()
        entry.save(update_fields=["body", "edited_at"])


def return_to_message(request, course, fragment):
    query = {"course": course.pk}
    if request.GET.get("page"):
        query["page"] = request.GET["page"]
    return redirect(reverse("courses:discussion_forum", query=query, fragment=fragment))


@login_required
@require_http_methods(["GET", "POST"])
def discussion_forum(request):
    allowed = forum_courses(request.user)
    student = request.user.profile.role == UserProfile.Role.STUDENT
    courses = list(allowed.only("code", "title", "is_active", "created_by_id").order_by("-is_active", "code"))
    selected = request.GET.get("course")
    course = None
    if selected is not None:
        course = next((item for item in courses if str(item.pk) == selected), None)
        if not course:
            raise Http404
    elif request.method == "POST":
        return HttpResponseBadRequest("Select a course before posting.")
    elif courses:
        course = courses[0]

    context = {"courses": courses, "course": course, "student": student}
    if not course:
        return render(request, "courses/forum.html", context)

    form = None
    question = None
    if "edit" in request.GET:
        target = request.GET["edit"]
        entry = own_message(request.user, course, target)
        edit_form = ForumForm(
            request.POST if request.method == "POST" else None,
            initial={"body": entry.body}, auto_id="edit-%s",
        )
        edit_form.fields["body"].widget.attrs["rows"] = 4
        if edit_form.is_valid():
            save_edit(request.user, course, target, edit_form.cleaned_data["body"])
            return return_to_message(request, course, target)
        context.update(editing=entry, edit_form=edit_form)
    elif request.method == "POST":
        action = request.POST.get("action")
        if action == "question":
            if not student:
                raise PermissionDenied
            form = ForumForm(request.POST)
        elif action == "comment":
            question_id = request.POST.get("question", "")
            if not question_id.isdecimal() or len(question_id) > 19:
                raise Http404
            question = get_object_or_404(course.forum_questions, pk=question_id)
            form = ForumForm(request.POST, auto_id=f"comment-{question.pk}-%s")
        else:
            return HttpResponseBadRequest("Choose a question or comment.")

        if form.is_valid():
            fragment = save_post(request.user, course, question, form.cleaned_data["body"])
            return return_to_message(request, course, fragment)

    questions = course.forum_questions.select_related("author").prefetch_related(
        Prefetch("comments", queryset=ForumComment.objects.select_related("author")),
    )
    page = Paginator(questions, 10).get_page(request.GET.get("page"))
    for post in page:
        post.comment_form = form if post == question else ForumForm(auto_id=f"comment-{post.pk}-%s")
    return render(request, "courses/forum.html", {
        **context, "question_form": form if form and not question else ForumForm(), "page": page,
    })
