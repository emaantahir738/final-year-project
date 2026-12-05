import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from .storage import PrivateDocumentStorage, document_upload_path


class Course(models.Model):
    code = models.CharField(max_length=20, unique=True)
    title = models.CharField(max_length=255)
    active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = [
            models.UniqueConstraint(
                fields=("active",), condition=Q(active=True), name="courses_single_active_course"
            ),
        ]

    def clean(self):
        super().clean()
        self.code = self.code.strip().upper()
        if not self.code:
            raise ValidationError({"code": "Course code is required."})

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.lectures.exists() or self.documents.exists():
            raise ValidationError("Courses with lectures or documents cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.title}"


class Lecture(models.Model):
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="lectures")
    number = models.PositiveIntegerField(validators=(MinValueValidator(1),))
    title = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("number",)
        constraints = [
            models.UniqueConstraint(fields=("course", "number"), name="courses_unique_lecture_number"),
            models.CheckConstraint(condition=Q(number__gt=0), name="courses_lecture_number_positive"),
        ]

    def clean(self):
        super().clean()
        if self.number is not None and self.number <= 0:
            raise ValidationError({"number": "Lecture number must be greater than zero."})
        if self.pk and self.course_id != type(self).objects.get(pk=self.pk).course_id:
            if self.topics.exists() or self.page_segments.exists():
                raise ValidationError({"course": "A lecture with dependent content cannot be moved."})

    def delete(self, *args, **kwargs):
        if self.topics.exists() or self.page_segments.exists():
            raise ValidationError("Lectures with topics or verified content cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"Lecture {self.number}: {self.title}"


class Topic(models.Model):
    lecture = models.ForeignKey(Lecture, on_delete=models.PROTECT, related_name="topics")
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255)
    keywords = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(fields=("lecture", "slug"), name="courses_unique_topic_slug"),
        ]

    def clean(self):
        super().clean()
        if not isinstance(self.keywords, list) or any(not isinstance(item, str) for item in self.keywords):
            raise ValidationError({"keywords": "Keywords must be a list of strings."})
        self.keywords = normalize_keywords(self.keywords)
        if self.pk and self.lecture_id != type(self).objects.get(pk=self.pk).lecture_id:
            if self.page_segments.exists():
                raise ValidationError({"lecture": "A topic with associated content cannot be moved."})

    def save(self, *args, **kwargs):
        if isinstance(self.keywords, list) and all(isinstance(item, str) for item in self.keywords):
            self.keywords = normalize_keywords(self.keywords)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.page_segments.exists():
            raise ValidationError("Topics with associated content cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.name


def normalize_keywords(keywords):
    seen = set()
    normalized = []
    for keyword in keywords:
        value = " ".join(keyword.split())
        key = value.casefold()
        if value and key not in seen:
            normalized.append(value)
            seen.add(key)
    return normalized


class Document(models.Model):
    class Kind(models.TextChoices):
        HANDOUT = "HANDOUT", "Handout"
        PAST_PAPER = "PAST_PAPER", "Past paper"

    class Status(models.TextChoices):
        UPLOADED = "UPLOADED", "Uploaded"
        PROCESSING = "PROCESSING", "Processing"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Needs review"
        READY = "READY", "Ready"
        FAILED = "FAILED", "Failed"
        RETIRED = "RETIRED", "Retired"

    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="documents")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    file = models.FileField(
        upload_to=document_upload_path,
        storage=PrivateDocumentStorage(),
        max_length=255,
    )
    original_name = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64)
    size_bytes = models.PositiveBigIntegerField()
    page_count = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="uploaded_documents"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.UPLOADED)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("course", "kind", "sha256"), name="courses_unique_document_digest"
            ),
        ]

    def delete(self, *args, **kwargs):
        raise ValidationError("Documents are retained; retire a document instead.")

    def __str__(self):
        return self.original_name


class PageSegment(models.Model):
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="segments")
    page_number = models.PositiveIntegerField(validators=(MinValueValidator(1),))
    segment_number = models.PositiveIntegerField(validators=(MinValueValidator(1),))
    text = models.TextField()
    lecture = models.ForeignKey(
        Lecture, on_delete=models.PROTECT, null=True, blank=True, related_name="page_segments"
    )
    topic = models.ForeignKey(
        Topic, on_delete=models.PROTECT, null=True, blank=True, related_name="page_segments"
    )
    warnings = models.JSONField(default=list, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_segments",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    excluded = models.BooleanField(default=False)
    exclusion_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("page_number", "segment_number")
        constraints = [
            models.UniqueConstraint(
                fields=("document", "page_number", "segment_number"),
                name="courses_unique_document_page_segment",
            ),
            models.CheckConstraint(
                condition=Q(page_number__gt=0) & Q(segment_number__gt=0),
                name="courses_page_segment_position_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(excluded=True, exclusion_reason__gt="")
                    | Q(excluded=False, exclusion_reason="")
                ),
                name="courses_segment_exclusion_reason_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    Q(excluded=True, verified_at__isnull=True, verified_by__isnull=True)
                    | Q(excluded=False, verified_at__isnull=True, verified_by__isnull=True)
                    | Q(excluded=False, verified_at__isnull=False)
                ),
                name="courses_segment_verification_consistent",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.document_id and self.document.kind != Document.Kind.HANDOUT:
            errors["document"] = "Extracted page segments belong to handout documents only."
        if self.lecture_id and self.document_id and self.lecture.course_id != self.document.course_id:
            errors["lecture"] = "The selected lecture must belong to the document course."
        if self.topic_id:
            if not self.lecture_id or self.topic.lecture_id != self.lecture_id:
                errors["topic"] = "The selected topic must belong to the selected lecture."
        if self.excluded and not self.exclusion_reason.strip():
            errors["exclusion_reason"] = "Provide a reason for excluding this segment."
        if not isinstance(self.warnings, list) or any(not isinstance(item, str) for item in self.warnings):
            errors["warnings"] = "Warnings must be a list of strings."
        if errors:
            raise ValidationError(errors)


def normalize_heading(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()
