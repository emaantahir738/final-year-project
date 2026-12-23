from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from openai import OpenAIError
from pydantic import ValidationError as OutputError

from apps.ingestion.services.mcqs import create_questions, papers
from apps.ingestion.services.english import require_english
from .models import MCQ, MCQS_PER_LECTURE
from .permissions import managed_courses, require_active_course


class GenerationForm(forms.Form):
    source = forms.ChoiceField(widget=forms.Select(attrs={"class": "form-select"}))
    count = forms.IntegerField(min_value=1, widget=forms.NumberInput(attrs={"class": "form-control"}))
    consent = forms.BooleanField(label="I have permission to send the lecture, existing questions and any selected exam to OpenAI.")

    def __init__(self, *args, course, remaining, **kwargs):
        super().__init__(*args, **kwargs)
        self.available = {str(p.pk): p for p in papers(course)}
        self.fields["source"].choices = [
            ("lecture", "Lecture content"),
            *[(pk, f"Past exam style — {p.display_title} ({p.original_filename})") for pk, p in self.available.items()],
        ]
        self.fields["count"].initial = min(5, remaining)
        self.fields["count"].widget.attrs["max"] = remaining
        self.remaining = remaining

    def clean_count(self):
        count = self.cleaned_data["count"]
        if count > self.remaining:
            raise ValidationError(f"Choose up to {self.remaining} more questions for this lecture.")
        return count


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def bank(request, course_id=None, lecture_id=None):
    courses = managed_courses(request.user).filter(is_active=True)
    context = {"courses": courses, "limit": MCQS_PER_LECTURE}
    if course_id is not None:
        course = get_object_or_404(courses, pk=course_id)
        lectures = course.lectures.annotate(total=Count("mcqs")).order_by("number")
        context.update(course=course, lectures=lectures)
    if lecture_id is not None:
        lecture = get_object_or_404(lectures, pk=lecture_id)
        remaining = MCQS_PER_LECTURE - lecture.total
        form = GenerationForm(request.POST if request.method == "POST" else None, course=course, remaining=remaining)
        if request.method == "POST" and remaining and form.is_valid():
            paper = form.available.get(form.cleaned_data["source"])
            try:
                create_questions(request.user, lecture, paper, form.cleaned_data["count"])
            except ValidationError as error:
                form.add_error(None, error)
            except (OpenAIError, OutputError):
                form.add_error(None, "Could not generate valid MCQs. Check API access and quota or retry with fewer questions.")
            except OSError:
                form.add_error(None, "Could not read the past paper. Check the stored file.")
            except IntegrityError:
                form.add_error(None, "The question bank changed. Refresh and retry.")
            else:
                messages.success(request, "MCQs generated. Review the answers before approving.")
                return redirect("courses:lecture_mcqs", course_id, lecture_id)
        questions = list(lecture.mcqs.select_related("past_paper"))
        context.update(lecture=lecture, remaining=remaining, form=form, questions=questions,
                       pending_ids=[q.pk for q in questions if not q.is_approved])
    return render(request, "courses/mcqs.html", context)


def validate_approval(question):
    require_english([question.question, question.options, question.explanation])


@login_required
@require_POST
@transaction.atomic
def approve_all(request, course_id, lecture_id):
    course = get_object_or_404(managed_courses(request.user).select_for_update(), pk=course_id)
    require_active_course(course)
    lecture = get_object_or_404(course.lectures, pk=lecture_id)
    # A second tab may have generated more questions since this review page loaded.
    displayed = set(request.POST.getlist("question_ids"))
    pending = lecture.mcqs.filter(is_approved=False)
    valid_ids = []
    skipped = 0
    for question in pending.select_for_update():
        if str(question.pk) not in displayed:
            continue
        try:
            validate_approval(question)
        except ValidationError:
            skipped += 1
        else:
            valid_ids.append(question.pk)
    if valid_ids:
        count = pending.filter(pk__in=valid_ids).update(is_approved=True)
        messages.success(request, f"Approved {count} MCQ{'s' if count != 1 else ''}.")
    elif not skipped:
        messages.info(request, "These MCQs no longer need approval.")
    if skipped:
        messages.warning(request, f"Skipped {skipped} MCQ{'s' if skipped != 1 else ''} with non-English content.")
    return redirect("courses:lecture_mcqs", course_id, lecture_id)


@login_required
@require_POST
def review(request, pk):
    question = get_object_or_404(
        MCQ.objects.select_related("lecture__course").filter(lecture__course__in=managed_courses(request.user)), pk=pk,
    )
    require_active_course(question.lecture.course)
    if request.POST.get("action") == "approve":
        try:
            validate_approval(question)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            question.is_approved = True
            question.save(update_fields=["is_approved"])
    elif request.POST.get("action") == "delete":
        question.delete()
    return redirect("courses:lecture_mcqs", question.lecture.course_id, question.lecture_id)
