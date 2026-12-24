from django.contrib import admin
from django.urls import include, path

from apps.accounts.views import home

admin.site.site_header = "Exam-Aware Study Assistant"
admin.site.site_title = "Study Assistant Administration"
admin.site.index_title = "Administration Dashboard"

urlpatterns = [
    path("", home, name="home"),
    path("accounts/", include("apps.accounts.urls")),
    path("admin/", admin.site.urls),
    path("courses/", include("apps.courses.urls")),
    path("quizzes/", include("apps.quizzes.urls")),
]
