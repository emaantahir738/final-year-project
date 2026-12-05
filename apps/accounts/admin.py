from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from .models import UserProfile


class SuperuserWritesMixin:
    def has_add_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


class ProfileInline(SuperuserWritesMixin, admin.StackedInline):
    model = UserProfile
    extra = 1
    max_num = 1


@admin.register(UserProfile)
class ProfileAdmin(SuperuserWritesMixin, admin.ModelAdmin):
    list_display = ("user", "role", "updated_at")
    list_filter = ("role",)
    list_select_related = ("user",)
    search_fields = ("user__username", "user__email")
    readonly_fields = ("created_at", "updated_at")


User = get_user_model()
admin.site.unregister(User)


@admin.register(User)
class AccountAdmin(SuperuserWritesMixin, UserAdmin):
    inlines = (ProfileInline,)
