"""Fixed-window quotas shared across workers through the configured cache."""
from hashlib import sha256
from time import time

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.utils.deprecation import MiddlewareMixin


def retry_after(scope, identity, limit, seconds):
    window, elapsed = divmod(int(time()), seconds)
    digest = sha256(str(identity).encode()).hexdigest()
    key = f"quota:{scope}:{window}:{digest}"
    if cache.add(key, 1, timeout=seconds + 1):
        return 0
    try:
        count = cache.incr(key)
    except ValueError:
        # The counter expired or was evicted between add and incr.
        return 1
    return seconds - elapsed if count > limit else 0


class RequestLimits(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method != "POST":
            return None
        name = request.resolver_match.view_name
        ip = request.META.get("REMOTE_ADDR", "unknown")
        if name in {"accounts:login", "admin:login"}:
            wait = retry_after("login", ip, settings.LOGIN_ATTEMPTS, 300)
        elif name == "accounts:register":
            wait = retry_after("register", ip, settings.REGISTRATION_ATTEMPTS, 3600)
        else:
            return None
        if wait:
            return HttpResponse(
                f"Too many attempts. Please try again in {wait} seconds.",
                status=429, headers={"Retry-After": str(wait)},
            )
        return None
