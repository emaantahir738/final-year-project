from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, MCQ
from apps.ingestion.services.mcqs import fingerprint
from .models import QuizAttempt, QuizQuestion, StudentAnswer
from .services import generate_quiz, submit_answer


def add_mcq(lecture, slot, text, source=MCQ.Source.LECTURE, approved=True):
    return lecture.mcqs.create(
        slot=slot, source=source, is_approved=approved, question=text,
        fingerprint=fingerprint(text), correct_answer="B",
        option_a="Alpha", option_b="Bravo", option_c="Charlie", option_d="Delta",
        explanation=f"Private explanation for {text}",
    )


class QuizTests(AccountTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.teacher = make_account("teacher", Role.TEACHER)
        cls.student = make_account("student", Role.STUDENT)
        cls.other = make_account("other", Role.STUDENT)
        cls.course = Course.objects.create(code="CS", title="Computing", created_by=cls.teacher)
        cls.course.students.add(cls.student, cls.other)
        cls.first = cls.course.lectures.create(number=1, title="Introduction")
        second = cls.course.lectures.create(number=2, title="Data")
        third = cls.course.lectures.create(number=3, title="Algorithms")
        cls.original = add_mcq(cls.first, 1, "First prompt")
        add_mcq(cls.first, 2, "Unapproved prompt", approved=False)
        add_mcq(second, 1, "Second prompt", MCQ.Source.PAST_PAPER)
        add_mcq(third, 1, "Third prompt")
        add_mcq(third, 2, "First prompt")
        cls.closed = Course.objects.create(code="OLD", title="Archived", created_by=cls.teacher, is_active=False)
        cls.closed.students.add(cls.student)
        cls.private = Course.objects.create(code="BIO", title="Biology", created_by=cls.teacher)
        add_mcq(cls.private.lectures.create(number=4, title="Biology"), 1, "Other course prompt")
        cls.configure = reverse("quizzes:configure")
        cls.history = reverse("quizzes:history")
        cls.availability = reverse("quizzes:availability")
        cls.dashboard = reverse("accounts:student_dashboard")
        cls.data = {"course": cls.course.pk, "scope": "course", "source": "both", "count": 3}

    def setUp(self):
        self.client.force_login(self.student)

    def start(self, **kwargs):
        response = self.client.post(self.configure, {**self.data, **kwargs})
        attempt = self.student.quiz_attempts.latest("pk")
        self.assertRedirects(response, reverse("quizzes:attempt", args=[attempt.pk]))
        return attempt

    def answer(self, question, choice="B", **kwargs):
        return self.client.post(reverse("quizzes:attempt", args=[question.attempt_id]), {
            "question_id": question.pk, "selected_answer": choice, **kwargs,
        })

    def test_setup_and_availability_only_include_unique_approved_enrolled_questions(self):
        response = self.client.get(self.configure)
        self.assertContains(response, "3 approved questions available")
        self.assertNotContains(response, self.private.title)
        self.assertNotContains(response, self.closed.title)
        self.assertNotContains(response, "prompt")
        for filters, expected in [
            ({}, 3), ({"source": "past_paper"}, 1), ({"source": "lecture"}, 2),
            ({"scope": "single", "lecture_start": 2, "source": "lecture"}, 0),
            ({"scope": "range", "lecture_start": 1, "lecture_end": 2}, 2),
        ]:
            response = self.client.get(self.availability, {**self.data, **filters})
            self.assertEqual(response.json(), {"available": expected})
        attempt = self.start()
        self.assertCountEqual(attempt.questions.values_list("question", flat=True), [
            "First prompt", "Second prompt", "Third prompt",
        ])
        self.assertEqual(list(attempt.questions.values_list("position", flat=True)), [1, 2, 3])

    def test_scope_and_source_are_applied_before_sampling(self):
        single = self.start(scope="single", lecture_start=2, count=1)
        self.assertEqual((single.lecture_start, single.lecture_end), (2, 2))
        self.assertEqual(single.questions.get().question, "Second prompt")
        ranged = self.start(scope="range", lecture_start=2, lecture_end=3, count=2, source="lecture")
        self.assertEqual((ranged.lecture_start, ranged.lecture_end), (2, 3))
        self.assertEqual({q.lecture_number for q in ranged.questions.all()}, {3})
        past = self.start(source="past_paper", count=1)
        self.assertEqual(past.questions.get().source, MCQ.Source.PAST_PAPER)
        feedback = self.client.get(self.answer(past.questions.get()).url)
        self.assertContains(feedback, "Past Paper")

    def test_invalid_configuration_and_insufficient_bank_never_create_attempts(self):
        for invalid in [
            {"count": 0}, {"count": 21}, {"count": "x"}, {"source": "unknown"},
            {"scope": "unknown"}, {"scope": "single"}, {"scope": "single", "lecture_start": 4},
            {"scope": "range", "lecture_start": 2, "lecture_end": 1},
            {"scope": "range", "lecture_start": 1}, {"course": "abc"},
            {"course": self.private.pk}, {"course": self.closed.pk},
        ]:
            with self.subTest(invalid=invalid):
                response = self.client.post(self.configure, {**self.data, **invalid, "count": invalid.get("count", 1)})
                self.assertTrue(response.context["form"].errors)
        response = self.client.post(self.configure, {**self.data, "count": 4})
        self.assertContains(response, "Only 3 approved")
        self.assertFalse(QuizAttempt.objects.exists())

    def test_check_without_javascript_does_not_start_quiz(self):
        response = self.client.post(self.configure, {**self.data, "source": "lecture", "action": "check"})
        self.assertContains(response, "2 approved questions available")
        self.assertFalse(QuizAttempt.objects.exists())

    def test_full_twenty_question_quiz_and_generation_rollback(self):
        for slot in range(3, 21):
            add_mcq(self.first, slot, f"Prompt {slot}")
        with patch.object(QuizQuestion.objects, "bulk_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                generate_quiz(self.student, self.course, 20)
        self.assertFalse(QuizAttempt.objects.exists())
        self.assertEqual(self.start(count=20).questions.count(), 20)

    def test_unanswered_questions_and_previews_do_not_reveal_answers(self):
        quiz = self.start()
        first, second, third = quiz.questions.all()
        url = reverse("quizzes:attempt", args=[quiz.pk])
        self.assertRedirects(self.client.get(reverse("quizzes:results", args=[quiz.pk])), url)
        for response in [self.client.get(url), self.answer(first, "X")]:
            self.assertContains(response, first.question)
            self.assertContains(response, 'type="radio"', count=4)
            for key, option in first.options:
                self.assertContains(response, f'value="{key}"')
                self.assertContains(response, option)
            for hidden in ["correct_answer", "Correct answer", "explanation", "checked", "is_correct",
                           second.question, third.question]:
                self.assertNotContains(response, hidden)
        for question in [first, second]:
            url = reverse("quizzes:feedback", args=[quiz.pk, question.pk])
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertFalse(StudentAnswer.objects.exists())

    def test_invalid_skipped_and_duplicate_answers_cannot_change_score(self):
        quiz = self.start()
        first, second, third = quiz.questions.all()
        for choice in ("", "a", "BB", "E", "1", " B "):
            self.assertEqual(self.answer(first, choice).status_code, 200)
        self.answer(second)
        self.answer(first, question_id=third.pk)
        self.assertFalse(StudentAnswer.objects.exists())
        self.answer(first)
        self.answer(first)
        self.answer(first, "A")
        quiz.refresh_from_db()
        self.assertEqual(quiz.score, 1)
        self.assertEqual(StudentAnswer.objects.get().selected_answer, "B")
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentAnswer.objects.create(quiz_question=first, selected_answer="A", is_correct=False)
        with self.assertRaises(ValidationError):
            submit_answer(self.student, quiz.pk, second.pk, "X")

    def test_failed_score_update_rolls_back_answer_and_completion(self):
        quiz = self.start(count=1)
        question = quiz.questions.get()
        with patch.object(QuizAttempt, "save", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                submit_answer(self.student, quiz.pk, question.pk, "B")
        quiz.refresh_from_db()
        self.assertFalse(StudentAnswer.objects.exists())
        self.assertEqual(quiz.score, 0)
        self.assertEqual(quiz.status, QuizAttempt.Status.IN_PROGRESS)
        self.assertIsNone(quiz.completed_at)
        self.assertTrue(submit_answer(self.student, quiz.pk, question.pk, "B").is_correct)

    def test_completed_review_remains_private_after_deactivation(self):
        quiz = self.start(count=1)
        self.answer(quiz.questions.get())
        self.course.is_active = False
        self.course.save()
        url = reverse("quizzes:results", args=[quiz.pk])
        self.assertContains(self.client.get(url), "Final score 1/1")
        self.assertContains(self.client.get(self.history), "Review results")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_resume_feedback_completion_results_and_latest_dashboard_score(self):
        dashboard = self.client.get(self.dashboard)
        self.assertContains(dashboard, self.configure)
        self.assertContains(dashboard, "Coming Soon", count=4)
        self.assertContains(dashboard, "0 completed")
        quiz = self.start(count=2)
        first, second = quiz.questions.all()
        response = self.client.get(self.answer(first).url)
        self.assertContains(response, "alert-success")
        self.assertContains(response, "Next Question")
        self.assertContains(response, first.explanation)
        self.assertNotContains(response, second.explanation)
        self.assertContains(self.client.get(self.configure), "Resume quiz")
        history = self.client.get(self.history)
        self.assertContains(history, "In Progress")
        self.assertContains(history, "1 of 2 answered")
        self.assertContains(history, "Resume quiz")
        self.assertContains(self.client.get(reverse("quizzes:attempt", args=[quiz.pk])), second.question)
        feedback = self.client.get(self.answer(second, "D").url)
        for text in ("alert-danger", "Incorrect", "Delta", "Bravo", second.explanation, "View results"):
            self.assertContains(feedback, text)
        quiz.refresh_from_db()
        self.assertEqual(quiz.score, 1)
        self.assertEqual(quiz.status, QuizAttempt.Status.COMPLETED)
        self.assertIsNotNone(quiz.completed_at)
        completed_at = quiz.completed_at
        results = reverse("quizzes:results", args=[quiz.pk])
        self.assertRedirects(self.answer(second), results)
        quiz.refresh_from_db()
        self.assertEqual(quiz.completed_at, completed_at)
        self.assertEqual(quiz.score, 1)
        review = self.client.get(results)
        for text in ("1/2", "50%", "1 correct", "1 incorrect", first.explanation, second.explanation,
                     self.dashboard, self.configure):
            self.assertContains(review, text)
        self.assertContains(self.client.get(self.history), "Review results")
        self.assertContains(self.client.get(self.dashboard), "Latest 1/2")
        self.answer(self.start(count=1).questions.get(), "A")
        dashboard = self.client.get(self.dashboard)
        self.assertContains(dashboard, "2 completed")
        self.assertContains(dashboard, "Latest 0/1")

    def test_snapshots_survive_bank_changes_and_deletion(self):
        quiz = self.start(count=1, scope="single", lecture_start=1)
        question = quiz.questions.get()
        self.first.mcqs.update(correct_answer="D", question="Edited", option_b="Changed", explanation="New")
        self.first.delete()
        question.refresh_from_db()
        self.assertIsNone(question.mcq_id)
        self.assertEqual(question.options, self.original.options)
        response = self.client.get(self.answer(question).url)
        for text in ("Correct", "First prompt", "Bravo", "Introduction", "Lecture Content", self.original.explanation):
            self.assertContains(response, text)
        quiz.refresh_from_db()
        self.assertEqual(quiz.score, 1)
        review = self.client.get(reverse("quizzes:results", args=[quiz.pk]))
        self.assertContains(review, self.original.explanation)
        self.assertNotContains(review, "Edited")

    def test_course_history_is_limited_to_the_students_own_attempts(self):
        own = self.start()
        generate_quiz(self.other, self.course, 1)
        for course_id in [self.private.pk, "invalid"]:
            self.assertRedirects(self.client.get(self.history, {"course": course_id}), self.dashboard)
        self.private.students.add(self.student)
        empty = self.client.get(self.history, {"course": self.private.pk})
        self.assertContains(empty, self.private.title)
        self.assertContains(empty, "No quizzes yet")
        generate_quiz(self.student, self.private, 1)
        filtered = self.client.get(self.history, {"course": self.course.pk})
        self.assertEqual(list(filtered.context["page"]), [own])
        self.assertNotContains(filtered, self.private.title)
        self.assertContains(self.client.get(self.history), self.private.title)

    def test_history_ownership_and_role_protection(self):
        quiz = self.start(count=1)
        question = quiz.questions.get()
        feedback = self.answer(question).url
        ongoing = self.start(count=1)
        self.client.force_login(self.other)
        self.assertContains(self.client.get(self.history), "No quizzes yet")
        for url in (feedback, reverse("quizzes:attempt", args=[ongoing.pk]),
                    reverse("quizzes:results", args=[quiz.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.answer(ongoing.questions.get()).status_code, 403)
        with self.assertRaises(PermissionDenied):
            submit_answer(self.other, ongoing.pk, ongoing.questions.get().pk, "B")
        self.assertEqual(StudentAnswer.objects.count(), 1)
        for url in (self.configure, self.history, self.availability, feedback,
                    reverse("quizzes:attempt", args=[ongoing.pk]), reverse("quizzes:results", args=[quiz.pk])):
            self.client.force_login(self.teacher)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.client.logout()
            self.assertRedirects(self.client.get(url), reverse("accounts:login") + "?next=" + url)

    def test_enrollment_revocation_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student)
        self.assertEqual(client.post(self.configure, self.data).status_code, 403)
        quiz = self.start(count=1)
        url = reverse("quizzes:attempt", args=[quiz.pk])
        self.assertEqual(client.post(url, {}).status_code, 403)
        self.course.students.remove(self.student)
        self.assertContains(self.client.get(self.configure), "no active course enrollments")
        self.assertNotContains(self.client.get(self.history), "Resume quiz")
        self.assertEqual(self.client.get(self.availability, self.data).status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.answer(quiz.questions.get()).status_code, 403)
        with self.assertRaises(PermissionDenied):
            generate_quiz(self.student, self.course, 1)
