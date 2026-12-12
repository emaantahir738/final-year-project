from django.shortcuts import redirect
from django.urls import reverse

from .views import dashboard_name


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
