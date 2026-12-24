"""Django settings for the local Exam-Aware Study Assistant."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
# Private academic document storage
PRIVATE_MEDIA_ROOT = BASE_DIR / "data" / "private_media"
load_dotenv(BASE_DIR / ".env")


def positive_int(name, default):
    try:
        value = int(os.getenv(name, default))
        if value > 0:
            return value
    except ValueError:
        pass
    raise ImproperlyConfigured(f"{name} must be a positive integer.")


PDF_MAX_SIZE_MB = positive_int("PDF_MAX_SIZE_MB", 25)
PAST_PAPER_MAX_SIZE_MB = positive_int("PAST_PAPER_MAX_SIZE_MB", max(50, PDF_MAX_SIZE_MB))
PDF_MAX_PAGES = positive_int("PDF_MAX_PAGES", 600)
PDF_MAX_CHARS = positive_int("PDF_MAX_CHARS", 300000)
AI_MAX_BATCHES = positive_int("AI_MAX_BATCHES", 10)
HANDOUTS_PER_DAY = positive_int("HANDOUTS_PER_DAY", 10)
MCQ_REQUESTS_PER_DAY = positive_int("MCQ_REQUESTS_PER_DAY", 60)
HANDOUT_QUEUE = os.getenv("HANDOUT_QUEUE", "false").lower() == "true"
LOGIN_ATTEMPTS = positive_int("LOGIN_ATTEMPTS", 20)
REGISTRATION_ATTEMPTS = positive_int("REGISTRATION_ATTEMPTS", 10)
STATIC_ROOT = BASE_DIR / "staticfiles"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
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
    "config.devserver",  # Override runserver before django.contrib.staticfiles.
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "apps.accounts.apps.AccountsConfig",
    "apps.quizzes.apps.QuizzesConfig",
    # Existing applications

    "apps.courses.apps.CoursesConfig",
    "apps.ingestion.apps.IngestionConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.accounts.middleware.security_headers",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Let CommonMiddleware correct missing trailing slashes before handling 404s.
    "apps.accounts.middleware.redirect_missing_page",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.accounts.limits.RequestLimits",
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
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"apps.accounts": {"handlers": ["console"], "level": "INFO", "propagate": False}},
}
