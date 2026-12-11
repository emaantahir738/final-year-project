"""Django settings for the local Exam-Aware Study Assistant."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
# PDF upload configuration

PRIVATE_MEDIA_ROOT = BASE_DIR / "data" / "private_media"
PDF_MAX_SIZE_MB = int(
    os.getenv("PDF_MAX_SIZE_MB", "25")
)
PDF_MAX_PAGES = int(
    os.getenv("PDF_MAX_PAGES", "600")
)
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
PDF_ALLOWED_EXTENSIONS = {".pdf"}
PDF_MAX_PAGES = 600
load_dotenv(BASE_DIR / ".env")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY or SECRET_KEY == "replace-with-a-local-secret":
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a generated local secret.")
debug_value = os.environ.get("DJANGO_DEBUG", "False").strip().lower()
if debug_value not in {"true", "false"}:
    raise ImproperlyConfigured("DJANGO_DEBUG must be True or False.")
DEBUG = debug_value == "true"
ALLOWED_HOSTS = [
    host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain at least one host.")
for host in ALLOWED_HOSTS:
    domain, port = split_domain_port(host.removeprefix("."))
    if host != "*" and (not domain or port):
        raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS entries must be hostnames without schemes or ports.")

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "apps.accounts.apps.AccountsConfig",
    # Existing applications

    "apps.courses.apps.CoursesConfig",
    "apps.ingestion.apps.IngestionConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": BASE_DIR / "db.sqlite3",
    # Reserve the writer before application-level email checks.
    "OPTIONS": {"transaction_mode": "IMMEDIATE"},
}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + validator}
    for validator in (
        "UserAttributeSimilarityValidator", "MinimumLengthValidator",
        "CommonPasswordValidator", "NumericPasswordValidator",
    )
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"apps.accounts": {"handlers": ["console"], "level": "INFO", "propagate": False}},
}
