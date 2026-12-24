from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import Course, Lecture, Topic, Document


# ============================================================
# Lecture Inline
# ============================================================


class LectureInline(admin.TabularInline):

    model = Lecture

    fields = (
        "number",
        "title",
        "discovery_source",
        "is_verified",
    )

    readonly_fields = ("discovery_source",)

    extra = 0

    show_change_link = True


# ============================================================
# Topic Inline
# ============================================================


class TopicInline(admin.TabularInline):

    model = Topic

    fields = (
        "sequence",
        "title",
        "discovery_source",
        "is_verified",
    )

    readonly_fields = ("discovery_source",)

    extra = 0

    show_change_link = True


# ============================================================
# Course Administration
# ============================================================


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "code",
        "title",
        "created_by",
        "is_active",
        "created_at",
    )

    search_fields = (
        "code",
        "title",
        "description",
    )

    list_filter = (
        "is_active",
        "created_at",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
        "enrollment_link",
    )

    list_select_related = ("created_by",)

    ordering = ("code",)

    list_per_page = 25

    inlines = [LectureInline]

    fieldsets = (

        ("Course Information", {
            "fields": (
                "code",
                "title",
                "description",
            )
        }),

        ("Ownership and Status", {
            "fields": (
                "created_by",
                "is_active",
            )
        }),

        ("Enrollment", {"fields": ("enrollment_link",)}),

        ("Timestamps", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),

    )

    @admin.display(description="Students")
    def enrollment_link(self, obj):
        if not obj.pk:
            return "Save the course before enrolling students."
        url = reverse("courses:manage_enrollments", args=[obj.pk])
        return format_html('<a href="{}">Manage Enrollments</a>', url)

    def has_delete_permission(self, request, obj=None):

        return False


# ============================================================
# Lecture Administration
# ============================================================


@admin.register(Lecture)
class LectureAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "course",
        "number",
        "title",
        "discovery_source",
        "is_verified",
    )

    list_filter = (
        "course",
        "discovery_source",
        "is_verified",
    )

    search_fields = (
        "title",
        "description",
        "course__code",
        "course__title",
    )

    readonly_fields = (
        "discovery_source",
        "created_at",
        "updated_at",
    )

    list_select_related = ("course",)

    ordering = (
        "course__code",
        "number",
    )

    list_per_page = 50

    inlines = [TopicInline]

    fieldsets = (

        ("Lecture Information", {
            "fields": (
                "course",
                "number",
                "title",
                "description",
            )
        }),

        ("Discovery and Verification", {
            "fields": (
                "discovery_source",
                "is_verified",
            )
        }),

        ("Timestamps", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),

    )

    def has_delete_permission(self, request, obj=None):

        return False


# ============================================================
# Topic Administration
# ============================================================


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "title",
        "lecture",
        "sequence",
        "discovery_source",
        "is_verified",
    )

    list_filter = (
        "lecture__course",
        "discovery_source",
        "is_verified",
    )

    search_fields = (
        "title",
        "normalized_title",
        "description",
        "lecture__title",
        "lecture__course__code",
    )

    readonly_fields = (
        "normalized_title",
        "discovery_source",
        "created_at",
        "updated_at",
    )

    list_select_related = (
        "lecture",
        "lecture__course",
    )

    ordering = (
        "lecture__course__code",
        "lecture__number",
        "sequence",
    )

    list_per_page = 50

    fieldsets = (

        ("Topic Information", {
            "fields": (
                "lecture",
                "title",
                "normalized_title",
                "sequence",
                "description",
            )
        }),

        ("Discovery and Verification", {
            "fields": (
                "discovery_source",
                "is_verified",
            )
        }),

        ("Timestamps", {
            "fields": (
                "created_at",
                "updated_at",
            )
        }),

    )

    def has_delete_permission(self, request, obj=None):

        return False


# ============================================================
# Document Administration
# ============================================================


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "original_filename",
        "course",
        "document_type",
        "total_pages",
        "formatted_file_size",
        "status",
        "uploaded_at",
    )

    list_filter = (
        "course",
        "document_type",
        "status",
        "uploaded_at",
    )

    search_fields = (
        "original_filename",
        "course__code",
        "file_hash",
    )

    list_select_related = (
        "course",
        "uploaded_by",
        "approved_by",
    )

    ordering = ("-uploaded_at",)

    list_per_page = 25

    readonly_fields = (
        "course",
        "uploaded_by",
        "document_type",
        "original_filename",
        "storage_path",
        "file_hash",
        "file_size",
        "total_pages",
        "status",
        "processing_version",
        "error_message",
        "uploaded_at",
        "processed_at",
        "approved_by",
        "approved_at",
    )

    fieldsets = (

        ("Document Information", {
            "fields": (
                "course",
                "uploaded_by",
                "document_type",
                "original_filename",
            )
        }),

        ("File Metadata", {
            "fields": (
                "storage_path",
                "file_hash",
                "file_size",
                "total_pages",
            )
        }),

        ("Processing Information", {
            "fields": (
                "status",
                "processing_version",
                "error_message",
                "uploaded_at",
                "processed_at",
            )
        }),

        ("Approval Information", {
            "fields": (
                "approved_by",
                "approved_at",
            )
        }),

    )

    @admin.display(description="File Size")
    def formatted_file_size(self, obj):

        size = obj.file_size

        if size >= 1024 * 1024:

            return f"{size / (1024 * 1024):.2f} MB"

        if size >= 1024:

            return f"{size / 1024:.2f} KB"

        return f"{size} bytes"

    @admin.display(description="Private Storage Path")
    def storage_path(self, obj):

        return obj.file.name if obj.file else "-"

    def has_add_permission(self, request):

        return False

    def has_change_permission(self, request, obj=None):

        return False

    def has_delete_permission(self, request, obj=None):

        return False
