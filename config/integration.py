"""CI only. Run Django client tests with disposable PostgreSQL and Redis services."""
import os

from django.core.exceptions import ImproperlyConfigured

if os.environ.get("CI") != "true":
    raise ImproperlyConfigured("Integration settings are for isolated CI jobs only.")

from .settings import *  # noqa: F403,E402
from .production import CACHES, DATABASES  # noqa: F401,E402
