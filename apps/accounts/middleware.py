from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import add_never_cache_headers

from .views import dashboard_name


# External assets used by the site fonts, icons and background image.
HTML_POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "script-src-attr 'none'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net",
    "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net",
    "img-src 'self' data: https://images.unsplash.com",
    "object-src 'none'",
    "frame-src 'self'",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
))


def security_headers(get_response):
    def middleware(request):
        response = get_response(request)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if response.get("Content-Type", "").split(";")[0] == "text/html":
            response.setdefault("Content-Security-Policy", HTML_POLICY)
        if hasattr(request, "user") and request.user.is_authenticated:
            add_never_cache_headers(response)
        return response

    return middleware


def redirect_missing_page(get_response):
    def middleware(request):
        response = get_response(request)
        if (
            response.status_code == 404
            and request.method == "GET"
            and request.headers.get("Sec-Fetch-Dest", "document") == "document"
            and request.accepts("text/html")
            and request.user.is_authenticated
            and hasattr(request.user, "profile")
        ):
            target = reverse(dashboard_name(request.user))
            if request.path != target:
                return redirect(target)
        return response

    return middleware
