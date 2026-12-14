
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    MinValueValidator,
    MaxValueValidator,
)
from django.db import models
from django.db.models import Q, F

from apps.courses.models import (
    Document,
    Lecture,
    Topic,
)


class OutlineVersion(models.Model):
    """An imported draft snapshot. Corrections create a new version."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="outlines")
    version = models.PositiveIntegerField()
    imported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    imported_at = models.DateTimeField(auto_now_add=True)
    extraction_version = models.CharField(max_length=32)
    payload = models.JSONField()
    warnings = models.JSONField(default=list)
    digest = models.CharField(max_length=64)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["document", "version"], name="unique_outline_version"),
            models.UniqueConstraint(fields=["document", "digest"], name="unique_outline_content"),
        ]


# ============================================================
# Document Page Model
# ============================================================


class DocumentPage(models.Model):

    class PageType(models.TextChoices):

        COVER = "cover", "Cover Page"
        CONTENTS = "contents", "Table of Contents"
        ACADEMIC = "academic", "Academic Content"
        MIXED = "mixed", "Mixed Content"
        BLANK = "blank", "Blank Page"
        IMAGE_ONLY = "image_only", "Image Only"
        UNREADABLE = "unreadable", "Unreadable"
        APPENDIX = "appendix", "Appendix"
        UNKNOWN = "unknown", "Unknown"

    class ExtractionMethod(models.TextChoices):

        PYMUPDF = "pymupdf", "PyMuPDF"
        PDFPLUMBER = "pdfplumber", "pdfplumber"
        NONE = "none", "Not Extracted"

    class ExtractionStatus(models.TextChoices):

        PENDING = "pending", "Pending"
        SUCCESS = "success", "Successful"
        PARTIAL = "partial", "Partial Extraction"
        FAILED = "failed", "Extraction Failed"
        NO_TEXT = "no_text", "No Extractable Text"

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="pages",
    )

    physical_page_number = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
    )

    printed_page_number = models.CharField(
        max_length=30,
        blank=True,
        null=True,
    )

    raw_text = models.TextField(blank=True)

    cleaned_text = models.TextField(blank=True)

    layout_data = models.JSONField(
        default=dict,
        blank=True,
    )

    page_type = models.CharField(
        max_length=20,
        choices=PageType.choices,
        default=PageType.UNKNOWN,
    )

    extraction_method = models.CharField(
        max_length=20,
        choices=ExtractionMethod.choices,
        default=ExtractionMethod.NONE,
    )

    extraction_status = models.CharField(
        max_length=20,
        choices=ExtractionStatus.choices,
        default=ExtractionStatus.PENDING,
    )

    extraction_warnings = models.JSONField(
        default=list,
        blank=True,
    )

    page_width = models.FloatField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )

    page_height = models.FloatField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:

        ordering = [
            "document",
            "physical_page_number",
        ]

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "document",
                    "physical_page_number",
                ],
                name="unique_physical_page_per_document",
            ),

            models.CheckConstraint(
                condition=Q(physical_page_number__gte=1),
                name="physical_page_at_least_one",
            ),

        ]

        indexes = [

            models.Index(
                fields=["document", "page_type"],
                name="page_doc_type_idx",
            ),

            models.Index(
                fields=["document", "extraction_status"],
                name="page_doc_status_idx",
            ),

        ]

    def clean(self):

        super().clean()

        if self.document_id:

            if (
                self.physical_page_number is not None
                and self.physical_page_number
                > self.document.total_pages
            ):

                raise ValidationError({
                    "physical_page_number": (
                        "Page number exceeds the total "
                        "number of document pages."
                    )
                })

    def __str__(self):

        return (
            f"{self.document.original_filename} - "
            f"Page {self.physical_page_number}"
        )


# ============================================================
# Page Segment Model
# ============================================================


class PageSegment(models.Model):

    class ContentType(models.TextChoices):

        ACADEMIC = "academic", "Academic Content"
        LECTURE_HEADING = "lecture_heading", "Lecture Heading"
        SUMMARY = "summary", "Lecture Summary"
        RECAP = "recap", "Recap"
        EXERCISE = "exercise", "Exercise"
        REFERENCES = "references", "References"
        FRONT_MATTER = "front_matter", "Front Matter"
        OTHER = "other", "Other"

    class MappingMethod(models.TextChoices):

        HEADING = "heading", "Heading Match"
        CATALOGUE = "catalogue", "Catalogue Match"
        FUZZY = "fuzzy", "Fuzzy Match"
        INHERITED = "inherited", "Inherited Context"
        LLM = "llm", "LLM Assisted"
        MANUAL = "manual", "Manual Mapping"
        UNRESOLVED = "unresolved", "Unresolved"

    class ReviewStatus(models.TextChoices):

        PROPOSED = "proposed", "Proposed"
        NEEDS_REVIEW = "needs_review", "Needs Review"
        APPROVED = "approved", "Approved"
        EXCLUDED = "excluded", "Excluded"

    page = models.ForeignKey(
        DocumentPage,
        on_delete=models.CASCADE,
        related_name="segments",
    )

    lecture = models.ForeignKey(
        Lecture,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="content_segments",
    )

    topic = models.ForeignKey(
        Topic,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="content_segments",
    )

    sequence = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
    )

    content = models.TextField()

    content_type = models.CharField(
        max_length=30,
        choices=ContentType.choices,
        default=ContentType.ACADEMIC,
    )

    start_block = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    end_block = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    lecture_confidence = models.FloatField(
        default=0.0,
        validators=[
            MinValueValidator(0.0),
            MaxValueValidator(1.0),
        ],
    )

    topic_confidence = models.FloatField(
        default=0.0,
        validators=[
            MinValueValidator(0.0),
            MaxValueValidator(1.0),
        ],
    )

    mapping_method = models.CharField(
        max_length=20,
        choices=MappingMethod.choices,
        default=MappingMethod.UNRESOLVED,
    )

    mapping_evidence = models.JSONField(
        default=dict,
        blank=True,
    )

    review_status = models.CharField(
        max_length=20,
        choices=ReviewStatus.choices,
        default=ReviewStatus.PROPOSED,
    )

    exclusion_reason = models.TextField(blank=True)

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reviewed_segments",
    )

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:

        ordering = ["page", "sequence"]

        constraints = [

            models.UniqueConstraint(
                fields=["page", "sequence"],
                name="unique_segment_sequence_per_page",
            ),

            models.CheckConstraint(
                condition=Q(sequence__gte=1),
                name="segment_sequence_at_least_one",
            ),

            models.CheckConstraint(
                condition=Q(
                    lecture_confidence__gte=0,
                    lecture_confidence__lte=1,
                ),
                name="valid_lecture_confidence",
            ),

            models.CheckConstraint(
                condition=Q(
                    topic_confidence__gte=0,
                    topic_confidence__lte=1,
                ),
                name="valid_topic_confidence",
            ),

            models.CheckConstraint(
                condition=(
                    Q(topic__isnull=True)
                    | Q(lecture__isnull=False)
                ),
                name="segment_topic_requires_lecture",
            ),

            models.CheckConstraint(
                condition=(
                    Q(
                        start_block__isnull=True,
                        end_block__isnull=True,
                    )
                    | Q(
                        start_block__isnull=False,
                        end_block__isnull=False,
                        end_block__gte=F("start_block"),
                    )
                ),
                name="valid_segment_block_range",
            ),

            models.CheckConstraint(
                condition=(
                    ~Q(review_status="excluded")
                    | ~Q(exclusion_reason="")
                ),
                name="excluded_segment_requires_reason",
            ),

            models.CheckConstraint(
                condition=(
                    ~Q(
                        review_status__in=[
                            "approved",
                            "excluded",
                        ]
                    )
                    | Q(
                        reviewed_by__isnull=False,
                        reviewed_at__isnull=False,
                    )
                ),
                name="reviewed_segment_requires_metadata",
            ),

            models.CheckConstraint(
                condition=(
                    ~Q(
                        review_status="approved",
                        content_type="academic",
                    )
                    | Q(
                        lecture__isnull=False,
                        topic__isnull=False,
                    )
                ),
                name="approved_academic_requires_mapping",
            ),

        ]

        indexes = [

            models.Index(
                fields=["page", "review_status"],
                name="segment_page_review_idx",
            ),

            models.Index(
                fields=["topic", "review_status"],
                name="segment_topic_review_idx",
            ),

            models.Index(
                fields=["lecture", "review_status"],
                name="segment_lecture_review_idx",
            ),

        ]

    def clean(self):

        super().clean()

        errors = {}

        # Validate topic and lecture relationships.

        if self.topic_id:

            if not self.lecture_id:

                errors["lecture"] = (
                    "A lecture is required when "
                    "a topic is selected."
                )

            elif self.topic.lecture_id != self.lecture_id:

                errors["topic"] = (
                    "The selected topic does not "
                    "belong to the selected lecture."
                )

        # Validate that the lecture belongs to the course.

        if self.page_id and self.lecture_id:

            document_course_id = self.page.document.course_id

            if self.lecture.course_id != document_course_id:

                errors["lecture"] = (
                    "The selected lecture does not "
                    "belong to the document's course."
                )

        # Excluded segments require a reason.

        if self.review_status == self.ReviewStatus.EXCLUDED:

            if not self.exclusion_reason.strip():

                errors["exclusion_reason"] = (
                    "Provide a reason for excluding "
                    "this segment."
                )

        # Prevent empty or whitespace-only segments.

        if not self.content.strip():

            errors["content"] = (
                "Segment content cannot be empty."
            )

        if errors:

            raise ValidationError(errors)

    def __str__(self):

        return (
            f"Page {self.page.physical_page_number} - "
            f"Segment {self.sequence}"
        )


# ============================================================
# Processing Job Model
# ============================================================


class ProcessingJob(models.Model):

    class Status(models.TextChoices):

        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    class Stage(models.TextChoices):

        QUEUED = "queued", "Queued"
        VALIDATING = "validating", "Validating"
        EXTRACTING = "extracting", "Extracting Pages"
        ANALYZING = "analyzing", "Analyzing Structure"
        CLEANING = "cleaning", "Cleaning Content"
        LECTURES = "lectures", "Discovering Lectures"
        TOPICS = "topics", "Discovering Topics"
        MAPPING = "mapping", "Mapping Content"
        LLM_ASSISTANCE = "llm_assistance", "LLM Assistance"
        PERSISTING = "persisting", "Saving Results"
        REPORTING = "reporting", "Generating Report"
        COMPLETED = "completed", "Completed"

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="processing_jobs",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    current_stage = models.CharField(
        max_length=30,
        choices=Stage.choices,
        default=Stage.QUEUED,
    )

    progress = models.PositiveIntegerField(
        default=0,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(100),
        ],
    )

    attempts = models.PositiveIntegerField(default=0)

    max_attempts = models.PositiveIntegerField(
        default=3,
        validators=[MinValueValidator(1)],
    )

    worker_token = models.CharField(
        max_length=64,
        blank=True,
    )

    error_message = models.TextField(blank=True)

    processing_report = models.JSONField(
        default=dict,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    started_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    heartbeat_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    completed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:

        ordering = ["created_at"]

        constraints = [

            models.CheckConstraint(
                condition=Q(
                    progress__gte=0,
                    progress__lte=100,
                ),
                name="valid_processing_progress",
            ),

            models.CheckConstraint(
                condition=Q(max_attempts__gte=1),
                name="job_max_attempts_at_least_one",
            ),

            models.CheckConstraint(
                condition=Q(
                    attempts__lte=F("max_attempts")
                ),
                name="job_attempts_within_limit",
            ),

            models.UniqueConstraint(
                fields=["document"],
                condition=Q(
                    status__in=["pending", "running"]
                ),
                name="one_active_job_per_document",
            ),

        ]

        indexes = [

            models.Index(
                fields=["status", "created_at"],
                name="job_status_created_idx",
            ),

            models.Index(
                fields=["status", "heartbeat_at"],
                name="job_status_heartbeat_idx",
            ),

        ]

    def __str__(self):

        return (
            f"Job {self.pk} - "
            f"{self.document.original_filename} - "
            f"{self.get_status_display()}"
        )


# ============================================================
# Mapping Revision Model
# ============================================================


class MappingRevision(models.Model):

    class ChangeSource(models.TextChoices):

        TEACHER = "teacher", "Teacher Correction"
        SYSTEM = "system", "System Remapping"
        LLM = "llm", "LLM Assisted Remapping"

    segment = models.ForeignKey(
        PageSegment,
        on_delete=models.PROTECT,
        related_name="mapping_revisions",
    )

    previous_mapping = models.JSONField(
        default=dict,
        blank=True,
    )

    new_mapping = models.JSONField(
        default=dict,
        blank=True,
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="mapping_changes",
    )

    change_source = models.CharField(
        max_length=20,
        choices=ChangeSource.choices,
        default=ChangeSource.SYSTEM,
    )

    change_reason = models.TextField()

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:

        ordering = ["-created_at"]

        constraints = [

            models.CheckConstraint(
                condition=(
                    ~Q(change_source="teacher")
                    | Q(changed_by__isnull=False)
                ),
                name="teacher_revision_requires_actor",
            ),

        ]

        indexes = [

            models.Index(
                fields=["segment", "created_at"],
                name="revision_segment_time_idx",
            ),

        ]

    def __str__(self):

        return (
            f"Revision {self.pk} - "
            f"Segment {self.segment_id}"
        )
