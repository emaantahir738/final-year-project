"""Production settings for an HTTPS deployment with shared services."""
import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F403

DEBUG = False
if "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("List production hostnames explicitly.")
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("Generate a strong production DJANGO_SECRET_KEY.")

SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = positive_int("DJANGO_HSTS_SECONDS", 300)
SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv("DJANGO_HSTS_SUBDOMAINS") == "true"
SECURE_HSTS_PRELOAD = os.getenv("DJANGO_HSTS_PRELOAD") == "true"
HANDOUT_QUEUE = True


def required(name):
    value = os.getenv(name)
    if not value:
        raise ImproperlyConfigured(f"Set {name} in production.")
    return value


DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "HOST": required("PGHOST"),
    "NAME": required("PGDATABASE"),
    "USER": required("PGUSER"),
    "PASSWORD": required("PGPASSWORD"),
    "PORT": os.getenv("PGPORT", "5432"),
    "OPTIONS": {"sslmode": os.getenv("PGSSLMODE", "verify-full")},
}}
CACHES = {"default": {
    "BACKEND": "django.core.cache.backends.redis.RedisCache",
    "LOCATION": required("REDIS_URL"),
    "KEY_PREFIX": "study_assistant",
}}
