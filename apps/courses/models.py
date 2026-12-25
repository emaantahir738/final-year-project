
import unicodedata
import uuid
from hashlib import sha256

from pathlib import Path

from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
from django.core.exceptions import ValidationError

from apps.accounts.models import UserProfile
from .storage import private_document_storage
from .validators import validate_english


# ============================================================
# Utility Functions
# ============================================================


def normalize_title(value):
    """Normalize academic titles for duplicate detection."""

    value = unicodedata.normalize("NFKC", value)

    return " ".join(value.casefold().split())


def document_upload_path(instance, filename):
    """Generate a unique private storage path for a PDF."""

    extension = Path(filename).suffix.lower()
    unique_filename = f"{uuid.uuid4().hex}{extension}"

    return f"handouts/course_{instance.course_id}/{unique_filename}"


# ============================================================
# Course Model
# ============================================================


def new_join_id():
    return uuid.uuid4().hex[:12].upper()


class Course(models.Model):
    join_id = models.CharField(max_length=32, unique=True, default=new_join_id, editable=False)
    capacity = models.PositiveIntegerField(null=True, blank=True, editable=False, validators=[MinValueValidator(1)])

    code = models.CharField(
        max_length=30,
        unique=True,
        validators=[
            RegexValidator(
                regex=r"^[A-Za-z0-9_-]+$",
                message=(
                    "Course code may contain letters, numbers, "
                    "underscores and hyphens only."
                ),
            )
        ],
    )

    title = models.CharField(max_length=255)

    description = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_courses",
    )

    students = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="enrolled_courses",
        through="CourseEnrollment",
        through_fields=("course", "student"),
        blank=True,
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:

        ordering = ["code"]
        indexes = [models.Index(fields=["created_by", "code"], name="course_owner_code_idx")]
        constraints = [
            models.CheckConstraint(condition=Q(capacity__gte=1), name="course_capacity_positive"),
        ]

        verbose_name = "Course"

        verbose_name_plural = "Courses"

    def clean(self):
        super().clean()

        self.code = self.code.strip().upper()
        self.title = self.title.strip()

    def save(self, *args, **kwargs):

        self.join_id = self.join_id.strip().upper()
        self.code = self.code.strip().upper()
        self.title = self.title.strip()

        super().save(*args, **kwargs)

    def require_seats(self, requested, *, exclude_id=None):
        """Call while holding the course row lock, before adding active enrollments."""
        if self.capacity is None:
            return
        active = self.enrollments.filter(status=CourseEnrollment.Status.ACTIVE)
        if exclude_id is not None:
            active = active.exclude(pk=exclude_id)
        remaining = self.capacity - active.count()
        if remaining < requested:
            if remaining <= 0:
                raise ValidationError("This course is full. No seats are available.")
            raise ValidationError(f"Only {remaining} seat{'s' if remaining != 1 else ''} available. Select fewer students.")

    def __str__(self):

        return f"{self.code} - {self.title}"


class CourseJoinKey(models.Model):
    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name="join_key")
    key_hash = models.CharField(max_length=128, editable=False)


class CourseEnrollment(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        INACTIVE = "INACTIVE", "Inactive"

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="enrollments")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="course_enrollments",
        limit_choices_to={"is_active": True, "profile__role": UserProfile.Role.STUDENT},
    )
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.ACTIVE)
    # Self-enrollments record the student. Legacy memberships have no recorded actor.
    enrolled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="enrollments_created",
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["course", "student"], name="unique_course_student"),
            models.CheckConstraint(
                condition=Q(status__in=["ACTIVE", "INACTIVE"]), name="course_enrollment_valid_status",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.status == self.Status.ACTIVE:
            # Direct ORM writes must respect the student FK's account and role restrictions.
            self._meta.get_field("student").validate(self.student_id, self)
            with transaction.atomic():
                course = Course.objects.select_for_update().get(pk=self.course_id)
                course.require_seats(1, exclude_id=self.pk)
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.course.code} · {self.student} ({self.get_status_display()})"


@receiver(m2m_changed, sender=CourseEnrollment)
def restrict_legacy_memberships(sender, instance, action, reverse, pk_set, using, **kwargs):
    # RelatedManager.add() bulk-inserts through rows without validating FK choices.
    if action != "pre_add" or not pk_set:
        return
    students = UserProfile.objects.using(using).filter(role=UserProfile.Role.STUDENT, user__is_active=True)
    if reverse:
        if not students.filter(user_id=instance.pk).exists():
            pk_set.clear()
    else:
        pk_set.intersection_update(students.filter(user_id__in=pk_set).values_list("user_id", flat=True))
    if pk_set:
        course_ids = pk_set if reverse else [instance.pk]
        for course in Course.objects.using(using).select_for_update().filter(pk__in=course_ids).order_by("pk"):
            course.require_seats(1 if reverse else len(pk_set))


class ForumQuestion(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="forum_questions")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]


class ForumComment(models.Model):
    question = models.ForeignKey(ForumQuestion, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        ordering = ["created_at", "pk"]


# ============================================================
# Lecture Model
# ============================================================


class Lecture(models.Model):

    class DiscoverySource(models.TextChoices):

        MANUAL = "manual", "Manual"
        HEADING = "heading", "PDF Heading"
        CONTENTS = "contents", "Table of Contents"
        BOOKMARK = "bookmark", "PDF Bookmark"
        INFERRED = "inferred", "Inferred"

    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name="lectures",
    )

    number = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
    )

    title = models.CharField(max_length=255, validators=[validate_english])

    description = models.TextField(blank=True, validators=[validate_english])

    discovery_source = models.CharField(
        max_length=20,
        choices=DiscoverySource.choices,
        default=DiscoverySource.MANUAL,
    )

    solved_examples = models.JSONField(default=list, editable=False)
    merged_sources = models.JSONField(default=dict, editable=False)
    from_outline = models.BooleanField(default=False, db_default=False, editable=False)
    is_verified = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:

        ordering = ["course", "number"]

        constraints = [

            models.UniqueConstraint(
                fields=["course", "number"],
                name="unique_lecture_number_per_course",
            ),

            models.CheckConstraint(
                condition=Q(number__gte=1),
                name="lecture_number_at_least_one",
            ),

        ]

    @property
    def current_sources(self):
        """An unrelated replacement of the lecture must reveal its source material."""
        if self.merged_sources and self.merged_sources["notes"] == sha256(self.description.encode()).hexdigest():
            return self.merged_sources
        return {}

    def merge_notes(self, notes, topics, document_id):
        documents = self.current_sources.get("documents", [])
        self.description = notes
        self.merged_sources = {
            "notes": sha256(notes.encode()).hexdigest(),
            "topics": [topic.content_digest for topic in topics],
            "documents": list(dict.fromkeys([*documents, document_id])),
        }

    def __str__(self):

        return (
            f"{self.course.code} - "
            f"Lecture {self.number}: {self.title}"
        )


# ============================================================
# Topic Model
# ============================================================


class Topic(models.Model):

    @property
    def content_digest(self):
        return sha256(f"{self.title}\0{self.description}".encode()).hexdigest()

    class DiscoverySource(models.TextChoices):

        MANUAL = "manual", "Manual"
        HEADING = "heading", "PDF Heading"
        SUMMARY = "summary", "Lecture Summary"
        CONTENTS = "contents", "Table of Contents"
        LLM = "llm", "LLM Suggested"
        INFERRED = "inferred", "Inferred"

    lecture = models.ForeignKey(
        Lecture,
        on_delete=models.CASCADE,
        related_name="topics",
    )

    title = models.CharField(max_length=255, validators=[validate_english])

    normalized_title = models.CharField(
        max_length=1024,
        editable=False,
    )

    sequence = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )

    description = models.TextField(blank=True, validators=[validate_english])

    discovery_source = models.CharField(
        max_length=20,
        choices=DiscoverySource.choices,
        default=DiscoverySource.MANUAL,
    )

    is_verified = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:

        ordering = ["lecture", "sequence", "id"]
        indexes = [models.Index(fields=["lecture", "sequence", "id"], name="topic_lecture_order_idx")]

        constraints = [

            models.UniqueConstraint(
                fields=["lecture", "normalized_title"],
                name="unique_normalized_topic_per_lecture",
            ),

            models.CheckConstraint(
                condition=Q(sequence__gte=1),
                name="topic_sequence_at_least_one",
            ),

        ]

    def clean(self):

        super().clean()

        self.title = self.title.strip()
        self.normalized_title = normalize_title(self.title)

    def save(self, *args, **kwargs):

        self.title = self.title.strip()
        self.normalized_title = normalize_title(self.title)

        update_fields = kwargs.get("update_fields")

        if update_fields is not None:

            if "title" in update_fields:

                kwargs["update_fields"] = (
                    set(update_fields) | {"normalized_title"}
                )

        super().save(*args, **kwargs)

    def __str__(self):

        return (
            f"{self.lecture.course.code} - "
            f"L{self.lecture.number} - {self.title}"
        )


# ============================================================
# Document Model
# ============================================================


class Document(models.Model):

    class DocumentType(models.TextChoices):

        HANDOUT = "handout", "Handouts"
        OUTLINE = "outline", "Outline"
        LECTURE = "lecture", "Lectures"
        PAST_PAPER = "past_paper", "Past Paper"
        OTHER = "other", "Other"
        PPTX = "pptx", "Lecture Slides"

    class Status(models.TextChoices):

        UPLOADED = "uploaded", "Uploaded"
        PROCESSING = "processing", "Processing"
        NEEDS_REVIEW = "needs_review", "Needs Review"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"
        ARCHIVED = "archived", "Archived"

    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="documents",
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="uploaded_documents",
    )

    document_type = models.CharField(
        max_length=20,
        choices=DocumentType.choices,
        default=DocumentType.HANDOUT,
    )

    title = models.CharField(max_length=255, blank=True)
    original_filename = models.CharField(max_length=255)
    status_before_archive = models.CharField(max_length=20, choices=Status.choices, blank=True)

    @property
    def display_title(self):
        return self.title or self.original_filename

    file = models.FileField(
        upload_to=document_upload_path,
        storage=private_document_storage,
        max_length=500,
    )

    file_hash = models.CharField(
        max_length=64,
        validators=[
            RegexValidator(
                regex=r"^[a-f0-9]{64}$",
                message="Invalid SHA-256 file hash.",
            )
        ],
    )

    file_size = models.PositiveBigIntegerField(
        validators=[MinValueValidator(1)],
        help_text="Original PDF size in bytes.",
    )

    total_pages = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.UPLOADED,
        db_index=True,
    )

    processing_version = models.CharField(
        max_length=50,
        blank=True,
    )

    error_message = models.TextField(blank=True)

    uploaded_at = models.DateTimeField(auto_now_add=True)

    processed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="approved_documents",
    )



    approved_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:

        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["course", "file_hash"], name="doc_course_hash_idx"),
            models.Index(fields=["course", "document_type", "-uploaded_at", "-id"], name="doc_course_type_recent_idx"),
            models.Index(fields=["-uploaded_at", "-id"], name="doc_recent_idx"),
        ]

        constraints = [

            models.UniqueConstraint(
                fields=["course", "file_hash"],
                condition=~Q(document_type="pptx"),
                name="unique_non_ppt_hash_per_course",
            ),

            models.CheckConstraint(
                condition=Q(total_pages__gte=1),
                name="document_has_at_least_one_page",
            ),

            models.CheckConstraint(
                condition=Q(file_size__gte=1),
                name="document_has_positive_file_size",
            ),

            models.CheckConstraint(
                condition=(
                    ~Q(status="ready")
                    | Q(
                        approved_by__isnull=False,
                        approved_at__isnull=False,
                    )
                ),
                name="ready_document_requires_approval",
            ),

        ]

    def __str__(self):

        return (
            f"{self.course.code} - "
            f"{self.original_filename}"
        )
class LecturePresentation(models.Model):

    lecture = models.ForeignKey(
        Lecture,
        on_delete=models.CASCADE,
        related_name="presentations"
    )

    document = models.OneToOneField(
        "courses.Document",
        on_delete=models.CASCADE,
        related_name="lecture_presentation"
    )

    total_slides = models.PositiveIntegerField(
        default=0
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def clean(self):

        if self.lecture_id and self.document_id:

            if self.lecture.course_id != self.document.course_id:

                raise ValidationError(
                    "Lecture and presentation must "
                    "belong to the same course."
                )

            if self.document.document_type != "pptx":

                raise ValidationError(
                    "The document must be a PowerPoint presentation."
                )

    def __str__(self):

        return f"{self.lecture} - PowerPoint"
class PresentationSlide(models.Model):

    presentation = models.ForeignKey(
        LecturePresentation,
        on_delete=models.CASCADE,
        related_name="slides"
    )

    slide_number = models.PositiveIntegerField()

    extracted_text = models.TextField(
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:

        ordering = ["slide_number"]

        constraints = [

            models.UniqueConstraint(
                fields=["presentation", "slide_number"],
                name="unique_presentation_slide_number"
            ),

            models.CheckConstraint(
                condition=models.Q(slide_number__gte=1),
                name="valid_presentation_slide_number"
            )

        ]

    def __str__(self):

        return f"Slide {self.slide_number}"


MCQS_PER_LECTURE = 20


class MCQ(models.Model):
    class Source(models.TextChoices):
        LECTURE = "lecture", "Lecture content"
        PAST_PAPER = "past_paper", "Past exam style"

    lecture = models.ForeignKey(Lecture, on_delete=models.CASCADE, related_name="mcqs")
    slot = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=12, choices=Source.choices)
    past_paper = models.ForeignKey(Document, null=True, blank=True, on_delete=models.SET_NULL)
    question = models.TextField()
    fingerprint = models.CharField(max_length=64, editable=False)
    option_a = models.TextField()
    option_b = models.TextField()
    option_c = models.TextField()
    option_d = models.TextField()
    correct_answer = models.CharField(max_length=1, choices=[(key, key) for key in "ABCD"])
    explanation = models.TextField()
    is_approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["slot"]
        constraints = [
            models.CheckConstraint(condition=Q(slot__range=(1, MCQS_PER_LECTURE)), name="mcq_slot_range"),
            models.UniqueConstraint(fields=["lecture", "slot"], name="mcq_lecture_slot"),
            models.UniqueConstraint(fields=["lecture", "fingerprint"], name="mcq_lecture_question"),
            models.CheckConstraint(condition=Q(correct_answer__in=list("ABCD")), name="mcq_valid_answer"),
        ]

    @property
    def options(self):
        return [(key, getattr(self, f"option_{key.lower()}")) for key in "ABCD"]
