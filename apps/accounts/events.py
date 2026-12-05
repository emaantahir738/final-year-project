"""Record authentication events without recording submitted credentials or session data."""
import logging

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

logger = logging.getLogger(__name__)


@receiver(user_logged_in)
def log_login(sender, user, **kwargs):
    logger.info("Login succeeded (user_id=%s)", user.pk)


@receiver(user_login_failed)
def log_failure(sender, **kwargs):
    logger.info("Login failed")


@receiver(user_logged_out)
def log_logout(sender, user, **kwargs):
    logger.info("Logout (user_id=%s)", getattr(user, "pk", None))
