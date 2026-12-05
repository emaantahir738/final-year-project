from django.contrib import admin

from .models import Course, Document, Lecture, PageSegment, Topic


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "active", "updated_at")
    list_filter = ("active",)
    search_fields = ("code", "title")
    readonly_fields = ("created_at", "updated_at")


@admin.register(Lecture)
class LectureAdmin(admin.ModelAdmin):
    list_display = ("course", "number", "title")
    list_filter = ("course",)
    search_fields = ("course__code", "title")
    readonly_fields = ("created_at", "updated_at")


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ("name", "lecture", "slug")
    list_filter = ("lecture__course",)
    search_fields = ("name", "slug", "keywords")
    readonly_fields = ("created_at", "updated_at")


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("original_name", "course", "kind", "status", "size_bytes", "created_at")
    list_filter = ("kind", "status", "course")
    search_fields = ("original_name", "course__code", "sha256")
    exclude = ("file",)
    readonly_fields = (
        "course", "kind", "private_file_status", "original_name", "sha256", "size_bytes", "page_count",
        "uploaded_by", "status", "created_at", "updated_at",
    )

    @admin.display(description="Private file")
    def private_file_status(self, obj):
        return "Stored privately" if obj.file else "File unavailable"

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(PageSegment)
class PageSegmentAdmin(admin.ModelAdmin):
    list_display = ("document", "page_number", "segment_number", "lecture", "topic", "verified_at", "excluded")
    list_filter = ("excluded", "document__course")
    search_fields = ("document__original_name", "text")
    readonly_fields = tuple(field.name for field in PageSegment._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
