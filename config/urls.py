from django.contrib import admin
from django.urls import include, path

from apps.accounts.views import home

urlpatterns = [
    path("", home, name="home"),
    path("accounts/", include("apps.accounts.urls")),
    path("", include("apps.courses.urls")),
    path("", include("apps.ingestion.urls")),
    path("admin/", admin.site.urls),
]
