from django.conf import settings
from django.db import models
from django.db.models import Q, F


ANSWER_CHOICES = [(key, key) for key in "ABCD"]


class QuizAttempt(models.Model):

    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        ABANDONED = "abandoned", "Abandoned"

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="quiz_attempts",
    )

    course = models.ForeignKey(
        "courses.Course",
        on_delete=models.PROTECT,
        related_name="quiz_attempts",
    )

    lecture_start = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    lecture_end = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    total_questions = models.PositiveIntegerField()

    score = models.PositiveIntegerField(default=0)

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
    )

    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

        constraints = [
            models.CheckConstraint(
                condition=Q(total_questions__gt=0),
                name="quiz_positive_question_count",
            ),
            models.CheckConstraint(
                condition=Q(score__lte=F("total_questions")),
                name="quiz_score_within_total",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        lecture_start__isnull=True,
                        lecture_end__isnull=True,
                    )
                    | Q(
                        lecture_start__isnull=False,
                        lecture_end__isnull=False,
                        lecture_start__gt=0,
                        lecture_end__gte=F("lecture_start"),
                    )
                ),
                name="quiz_valid_lecture_range",
            ),
        ]

    @property
    def percentage(self):
        return round(
            (self.score / self.total_questions) * 100, 2
        ) if self.total_questions else 0

    def __str__(self):
        return f"Quiz {self.pk} - {self.student.username}"


class QuizQuestion(models.Model):

    attempt = models.ForeignKey(
        QuizAttempt,
        on_delete=models.CASCADE,
        related_name="questions",
    )

    mcq = models.ForeignKey(
        "courses.MCQ",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="quiz_questions",
    )

    position = models.PositiveIntegerField()

    lecture_number = models.PositiveIntegerField()
    lecture_title = models.TextField()

    source = models.CharField(max_length=12)

    question = models.TextField()
    option_a = models.TextField()
    option_b = models.TextField()
    option_c = models.TextField()
    option_d = models.TextField()

    correct_answer = models.CharField(
        max_length=1,
        choices=ANSWER_CHOICES,
    )

    explanation = models.TextField()

    class Meta:
        ordering = ["position"]

        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "position"],
                name="unique_quiz_question_position",
            ),
            models.UniqueConstraint(
                fields=["attempt", "mcq"],
                name="unique_mcq_per_attempt",
            ),
            models.CheckConstraint(
                condition=Q(position__gt=0),
                name="quiz_question_positive_position",
            ),
            models.CheckConstraint(
                condition=Q(correct_answer__in=list("ABCD")),
                name="quiz_question_valid_correct_answer",
            ),
        ]

    @property
    def options(self):
        return [
            (key, getattr(self, f"option_{key.lower()}"))
            for key in "ABCD"
        ]

    def __str__(self):
        return f"Quiz {self.attempt_id} - Question {self.position}"


class StudentAnswer(models.Model):

    quiz_question = models.OneToOneField(
        QuizQuestion,
        on_delete=models.CASCADE,
        related_name="student_answer",
    )

    selected_answer = models.CharField(
        max_length=1,
        choices=ANSWER_CHOICES,
    )

    is_correct = models.BooleanField()

    answered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(selected_answer__in=list("ABCD")),
                name="quiz_valid_selected_answer",
            ),
        ]

    def __str__(self):
        return f"Answer to question {self.quiz_question_id}"