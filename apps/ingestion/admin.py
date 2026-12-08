from django.contrib import admin

# Register your models here.

from django.contrib import admin

from .models import (
    DocumentPage,
    PageSegment,
    ProcessingJob,
    MappingRevision,
)


# ============================================================
# Read-Only Administration
# ============================================================


class ReadOnlyAdmin(admin.ModelAdmin):

    def has_add_permission(self, request):

        return False

    def has_change_permission(self, request, obj=None):

        return False

    def has_delete_permission(self, request, obj=None):

        return False


# ============================================================
# Document Page Administration
# ============================================================


@admin.register(DocumentPage)
class DocumentPageAdmin(ReadOnlyAdmin):

    list_display = (
        "id",
        "document",
        "physical_page_number",
        "printed_page_number",
        "page_type",
        "extraction_method",
        "extraction_status",
        "character_count",
    )

    list_filter = (
        "document__course",
        "page_type",
        "extraction_method",
        "extraction_status",
    )

    search_fields = (
        "document__original_filename",
        "document__course__code",
        "raw_text",
        "cleaned_text",
    )

    list_select_related = (
        "document",
        "document__course",
    )

    ordering = (
        "document",
        "physical_page_number",
    )

    list_per_page = 50

    fieldsets = (

        ("Page Information", {
            "fields": (
                "document",
                "physical_page_number",
                "printed_page_number",
                "page_type",
            )
        }),

        ("Extraction Information", {
            "fields": (
                "extraction_method",
                "extraction_status",
                "extraction_warnings",
            )
        }),

        ("Extracted Content", {
            "fields": (
                "raw_text",
                "cleaned_text",
            )
        }),

        ("Layout Information", {
            "fields": (
                "page_width",
                "page_height",
                "layout_data",
            ),
            "classes": ("collapse",),
        }),

        ("Timestamps", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),

    )

    @admin.display(description="Characters")
    def character_count(self, obj):

        return len(obj.cleaned_text)


# ============================================================
# Page Segment Administration
# ============================================================


@admin.register(PageSegment)
class PageSegmentAdmin(ReadOnlyAdmin):

    list_display = (
        "id",
        "course_code",
        "physical_page",
        "sequence",
        "lecture",
        "topic",
        "content_type",
        "lecture_confidence_display",
        "topic_confidence_display",
        "review_status",
    )

    list_filter = (
        "page__document__course",
        "content_type",
        "mapping_method",
        "review_status",
    )

    search_fields = (
        "content",
        "topic__title",
        "lecture__title",
        "page__document__original_filename",
        "page__document__course__code",
    )

    list_select_related = (
        "page",
        "page__document",
        "page__document__course",
        "lecture",
        "lecture__course",
        "topic",
        "topic__lecture",
        "topic__lecture__course",
        "reviewed_by",
    )

    ordering = (
        "page__document",
        "page__physical_page_number",
        "sequence",
    )

    list_per_page = 50

    fieldsets = (

        ("Source Information", {
            "fields": (
                "page",
                "sequence",
                "start_block",
                "end_block",
            )
        }),

        ("Academic Mapping", {
            "fields": (
                "lecture",
                "topic",
                "content_type",
                "mapping_method",
                "lecture_confidence",
                "topic_confidence",
            )
        }),

        ("Content", {
            "fields": ("content",)
        }),

        ("Mapping Evidence", {
            "fields": ("mapping_evidence",)
        }),

        ("Review Information", {
            "fields": (
                "review_status",
                "exclusion_reason",
                "reviewed_by",
                "reviewed_at",
            )
        }),

        ("Timestamps", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),

    )

    @admin.display(
        description="Course",
        ordering="page__document__course__code",
    )
    def course_code(self, obj):

        return obj.page.document.course.code

    @admin.display(
        description="PDF Page",
        ordering="page__physical_page_number",
    )
    def physical_page(self, obj):

        return obj.page.physical_page_number

    @admin.display(
        description="Lecture Confidence",
        ordering="lecture_confidence",
    )
    def lecture_confidence_display(self, obj):

        return f"{obj.lecture_confidence * 100:.1f}%"

    @admin.display(
        description="Topic Confidence",
        ordering="topic_confidence",
    )
    def topic_confidence_display(self, obj):

        return f"{obj.topic_confidence * 100:.1f}%"


# ============================================================
# Processing Job Administration
# ============================================================


@admin.register(ProcessingJob)
class ProcessingJobAdmin(ReadOnlyAdmin):

    list_display = (
        "id",
        "document",
        "status",
        "current_stage",
        "progress_display",
        "attempts_display",
        "created_at",
        "completed_at",
    )

    list_filter = (
        "status",
        "current_stage",
        "document__course",
        "created_at",
    )

    search_fields = (
        "document__original_filename",
        "document__course__code",
        "error_message",
        "worker_token",
    )

    list_select_related = (
        "document",
        "document__course",
    )

    ordering = ("-created_at",)

    list_per_page = 25

    fieldsets = (

        ("Job Information", {
            "fields": (
                "document",
                "status",
                "current_stage",
                "progress",
            )
        }),

        ("Worker Information", {
            "fields": (
                "worker_token",
                "attempts",
                "max_attempts",
                "heartbeat_at",
            )
        }),

        ("Processing Results", {
            "fields": (
                "processing_report",
                "error_message",
            )
        }),

        ("Timestamps", {
            "fields": (
                "created_at",
                "started_at",
                "completed_at",
            )
        }),

    )

    @admin.display(
        description="Progress",
        ordering="progress",
    )
    def progress_display(self, obj):

        return f"{obj.progress}%"

    @admin.display(
        description="Attempts",
        ordering="attempts",
    )
    def attempts_display(self, obj):

        return f"{obj.attempts}/{obj.max_attempts}"


# ============================================================
# Mapping Revision Administration
# ============================================================


@admin.register(MappingRevision)
class MappingRevisionAdmin(ReadOnlyAdmin):

    list_display = (
        "id",
        "segment",
        "changed_by",
        "change_source",
        "created_at",
    )

    list_filter = (
        "change_source",
        "created_at",
    )

    search_fields = (
        "change_reason",
        "segment__content",
        "segment__page__document__original_filename",
    )

    list_select_related = (
        "segment",
        "segment__page",
        "changed_by",
    )

    ordering = ("-created_at",)

    list_per_page = 50

    fieldsets = (

        ("Revision Information", {
            "fields": (
                "segment",
                "changed_by",
                "change_source",
                "change_reason",
            )
        }),

        ("Mapping Changes", {
            "fields": (
                "previous_mapping",
                "new_mapping",
            )
        }),

        ("Timestamp", {
            "fields": ("created_at",)
        }),

    )
