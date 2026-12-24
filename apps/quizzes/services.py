from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Min, Q
from django.utils import timezone

from apps.courses.enrollments import available_courses
from apps.courses.models import MCQ
from .models import QuizAttempt, QuizQuestion, StudentAnswer


MAX_QUESTIONS = 20
BOTH = "both"


def question_pool(course, source, lecture_start=None, lecture_end=None):
    pool = MCQ.objects.filter(lecture__course=course, is_approved=True)
    if source == BOTH:
        pool = pool.filter(source__in=MCQ.Source.values)
    elif source in MCQ.Source.values:
        pool = pool.filter(source=source)
    else:
        raise ValidationError("Select a valid question source.")

    if lecture_start is not None or lecture_end is not None:
        if not lecture_start or not lecture_end or lecture_start > lecture_end:
            raise ValidationError("Select a valid lecture range.")
        bounds = {lecture_start, lecture_end}
        if course.lectures.filter(number__in=bounds).count() != len(bounds):
            raise ValidationError("Select lectures that belong to this course.")
        pool = pool.filter(lecture__number__range=(lecture_start, lecture_end))

    # The bank only enforces fingerprint uniqueness within a single lecture.
    unique = pool.order_by().values("fingerprint").annotate(first_id=Min("pk"))
    return MCQ.objects.filter(pk__in=unique.values("first_id"))


@transaction.atomic
def generate_quiz(student, course, count, source=BOTH, lecture_start=None, lecture_end=None):
    if not available_courses(student).filter(pk=course.pk).exists():
        raise PermissionDenied
    if not 1 <= count <= MAX_QUESTIONS:
        raise ValidationError(f"Choose between 1 and {MAX_QUESTIONS} questions.")
    pool = question_pool(course, source, lecture_start, lecture_end)
    selected = list(pool.select_related("lecture").defer(
        "lecture__description", "lecture__merged_sources", "lecture__solved_examples",
    ).order_by("?")[:count])
    if len(selected) < count:
        available = len(selected)
        noun = "question is" if available == 1 else "questions are"
        raise ValidationError(
            f"Only {available} approved {noun} available. "
            "Choose fewer questions or broaden your selection."
        )

    attempt = QuizAttempt.objects.create(
        student=student, course=course, total_questions=count,
        lecture_start=lecture_start, lecture_end=lecture_end,
    )
    QuizQuestion.objects.bulk_create([
        QuizQuestion(
            attempt=attempt, mcq=mcq, position=position,
            lecture_number=mcq.lecture.number, lecture_title=mcq.lecture.title,
            source=mcq.source, question=mcq.question,
            option_a=mcq.option_a, option_b=mcq.option_b,
            option_c=mcq.option_c, option_d=mcq.option_d,
            correct_answer=mcq.correct_answer, explanation=mcq.explanation,
        )
        for position, mcq in enumerate(selected, start=1)
    ])
    return attempt


def history(student):
    return student.quiz_attempts.select_related("course").annotate(
        answered=Count("questions__student_answer"),
        can_resume=Q(status=QuizAttempt.Status.IN_PROGRESS, course__in=available_courses(student)),
    ).order_by("-started_at", "-pk")


def dashboard_summary(student):
    completed = student.quiz_attempts.filter(status=QuizAttempt.Status.COMPLETED)
    return {
        "completed": completed.count(),
        "latest": completed.order_by("-completed_at", "-pk").first(),
    }


def owned_attempt(student, attempt_id):
    attempt = student.quiz_attempts.select_related("course").filter(pk=attempt_id).first()
    if not attempt or attempt.status == QuizAttempt.Status.ABANDONED:
        raise PermissionDenied
    if (attempt.status == QuizAttempt.Status.IN_PROGRESS
            and not available_courses(student).filter(pk=attempt.course_id).exists()):
        raise PermissionDenied
    return attempt


def next_question(attempt):
    return attempt.questions.filter(student_answer__isnull=True).first()


@transaction.atomic
def submit_answer(student, attempt_id, question_id, selected_answer):
    # Serialize submissions on the attempt. SQLite uses BEGIN IMMEDIATE.
    attempt = student.quiz_attempts.select_for_update().filter(
        pk=attempt_id, course__in=available_courses(student),
    ).first()
    if attempt is None:
        raise PermissionDenied
    if selected_answer not in ("A", "B", "C", "D"):
        raise ValidationError("Choose A, B, C or D.")
    question = next_question(attempt)
    if (attempt.status != QuizAttempt.Status.IN_PROGRESS
            or question is None or question.pk != question_id):
        raise ValidationError("This question is no longer current. Your saved answers are unchanged.")

    answer = StudentAnswer.objects.create(
        quiz_question=question, selected_answer=selected_answer,
        is_correct=selected_answer == question.correct_answer,
    )
    if answer.is_correct:
        attempt.score += 1
    if not attempt.questions.filter(student_answer__isnull=True).exists():
        attempt.status = QuizAttempt.Status.COMPLETED
        attempt.completed_at = timezone.now()
    attempt.save(update_fields=["score", "status", "completed_at"])
    return answer


def results(attempt):
    return {
        "attempt": attempt,
        "incorrect": attempt.total_questions - attempt.score,
        "questions": attempt.questions.select_related("student_answer"),
    }
