from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.decorators import student_required
from . import services
from .forms import AnswerForm, QuizForm
from .models import QuizAttempt


@student_required
@require_http_methods(["GET", "POST"])
def configure(request):
    form = QuizForm(
        request.POST if request.method == "POST" else None, student=request.user,
        initial={"course": request.GET.get("course")},
    )
    available = None
    if form.is_valid():
        try:
            if request.POST.get("action") != "check":
                attempt = services.generate_quiz(
                    request.user, count=form.cleaned_data["count"], **form.selection(),
                )
                return redirect("quizzes:attempt", attempt.pk)
            available = services.question_pool(**form.selection()).count()
        except ValidationError as error:
            form.add_error(None, error)
    elif not form.is_bound and form.selected_course:
        available = services.question_pool(form.selected_course, services.BOTH).count()
        form.initial["count"] = min(5, available) or 1
    return render(request, "quizzes/configure.html", {
        "form": form, "available": available,
        "ongoing": services.history(request.user).filter(can_resume=True).first(),
    })


@student_required
@require_GET
def availability(request):
    form = QuizForm({**request.GET.dict(), "count": 1}, student=request.user)
    if not form.is_valid():
        return JsonResponse({"available": None}, status=400)
    try:
        count = services.question_pool(**form.selection()).count()
    except ValidationError:
        # The lecture list changed between validation and the count.
        return JsonResponse({"available": None}, status=400)
    return JsonResponse({"available": count})


@student_required
@require_GET
def history(request):
    attempts = services.history(request.user)
    course = None
    course_id = request.GET.get("course")
    if course_id is not None:
        if not course_id.isdecimal() or len(course_id) > 19:
            raise Http404
        course = get_object_or_404(request.user.enrolled_courses, pk=course_id)
        attempts = attempts.filter(course=course)
    page = Paginator(attempts, 10).get_page(request.GET.get("page"))
    return render(request, "quizzes/history.html", {"page": page, "course": course})


@student_required
@require_http_methods(["GET", "POST"])
def attempt(request, attempt_id):
    quiz = services.owned_attempt(request.user, attempt_id)
    if quiz.status == QuizAttempt.Status.COMPLETED:
        return redirect("quizzes:results", quiz.pk)
    question = services.next_question(quiz)
    if question is None:
        return redirect("quizzes:results", quiz.pk)
    form = AnswerForm(request.POST if request.method == "POST" else None, question=question)
    if form.is_valid():
        try:
            answer = services.submit_answer(request.user, quiz.pk, **form.cleaned_data)
        except ValidationError as error:
            messages.warning(request, error.messages[0])
            return redirect("quizzes:attempt", quiz.pk)
        return redirect("quizzes:feedback", quiz.pk, answer.quiz_question_id)
    return render(request, "quizzes/attempt.html", {
        "attempt": quiz, "form": form, "prompt": question.question,
        "lecture_number": question.lecture_number, "lecture_title": question.lecture_title,
        "position": question.position, "answered": question.position - 1,
    })


@student_required
@require_GET
def feedback(request, attempt_id, question_id):
    quiz = services.owned_attempt(request.user, attempt_id)
    question = quiz.questions.select_related("student_answer").filter(
        pk=question_id, student_answer__isnull=False,
    ).first()
    if question is None:
        raise PermissionDenied
    return render(request, "quizzes/feedback.html", {
        "attempt": quiz, "question": question, "position": question.position,
        "answered": question.position,
    })


@student_required
@require_GET
def results(request, attempt_id):
    quiz = services.owned_attempt(request.user, attempt_id)
    if quiz.status != QuizAttempt.Status.COMPLETED:
        return redirect("quizzes:attempt", quiz.pk)
    return render(request, "quizzes/results.html", services.results(quiz))
