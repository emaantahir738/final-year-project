from django.http import JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .forms import UploadForm
from .materials import library, save_upload, with_outline_status
from .models import Document
from .permissions import managed_courses, require_active_course


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def course_outlines(request, course_id):
    courses = managed_courses(request.user)
    course = get_object_or_404(courses, pk=course_id)
    form = UploadForm(
        {"course": course.pk, "document_type": Document.DocumentType.OUTLINE,
         "title": request.POST.get("title", "")} if request.method == "POST" else None,
        request.FILES or None, courses=courses, initial={"document_type": Document.DocumentType.OUTLINE},
    )
    if request.method == "POST":
        require_active_course(course)
        response = save_upload(request, form)
        if response is not None:
            return response
    documents = with_outline_status(course.documents.filter(document_type=Document.DocumentType.OUTLINE)).exclude(
        status=Document.Status.ARCHIVED,
    ).order_by("-uploaded_at", "-pk")
    return render(request, "courses/course_outlines.html", {
        "course": course, "documents": Paginator(documents, 12).get_page(request.GET.get("page")), "form": form,
        "cancel_url": reverse("courses:course_detail", args=[course.pk]),
    })


@login_required
@require_GET
@never_cache
def workspace(request, pk, version=None):
    """Keep existing structured drafts available for reading and export."""
    document = get_object_or_404(library(request.user).select_related("course"), pk=pk)
    versions = document.outlines.all()
    draft = get_object_or_404(versions, version=version) if version is not None else versions.first()
    if not draft:
        return redirect("courses:course_outlines", course_id=document.course_id)
    return render(request, "courses/outlines.html", {
        "document": document, "draft": draft,
        "versions": versions.only("version", "imported_at"),
        "cancel_url": reverse("courses:document_detail", args=[pk]),
    })


@login_required
@require_GET
@never_cache
def download(request, pk, version):
    document = get_object_or_404(library(request.user), pk=pk)
    draft = get_object_or_404(document.outlines, version=version)
    response = JsonResponse(draft.payload, json_dumps_params={"indent": 2, "ensure_ascii": False})
    response["Content-Disposition"] = f'attachment; filename="outline-{pk}-v{draft.version}.json"'
    return response
