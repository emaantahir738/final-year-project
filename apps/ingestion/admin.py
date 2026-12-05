from django.contrib import admin

from .models import Job


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("id", "kind", "status", "attempts", "error_code", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("idempotency_key", "error_code")
    readonly_fields = tuple(field.name for field in Job._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False
