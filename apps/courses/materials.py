"""Teacher-only library. Only an explicit generation request starts AI processing."""
import logging
from itertools import batched
from django.shortcuts import render
from .forms import PowerPointUploadForm
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import OuterRef, Q, Subquery
from django.db.models.deletion import ProtectedError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.limits import retry_after
from apps.ingestion.models import ProcessingJob
from apps.ingestion.services.handouts import basic_outline, existing_handout, save_basic_outline
from apps.ingestion.services.validator import validate_pdf
from .models import Course, Document
from .permissions import managed_courses, require_active_course
from django.core.exceptions import ValidationError
from .models import LecturePresentation

from apps.ingestion.services.pptx_processor import (
    save_pptx_presentation
)

logger = logging.getLogger(__name__)


class UploadForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.none())
    document_type = forms.ChoiceField(choices=Document.DocumentType.choices, label="Material type",
                                      initial=Document.DocumentType.HANDOUT)
    title = forms.CharField(max_length=255, required=False, label="Document title",
                            help_text="Changing the material type resets this title. You can edit it afterward.")
    file = forms.FileField(label="PDF file", max_length=255, widget=forms.FileInput(
        attrs={"accept": ".pdf,application/pdf"},
    ))

    def __init__(self, *args, courses, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self["document_type"].value()
        if kind in Document.DocumentType.values:
            self.initial.setdefault("title", Document.DocumentType(kind).label)
        self.fields["course"].queryset = courses.filter(is_active=True)
        self.fields["file"].help_text = (
            f"Up to {settings.PDF_MAX_SIZE_MB} MB and {settings.PDF_MAX_PAGES} pages. "
            "Password-protected PDFs are not supported."
        )
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-select" if isinstance(field.widget, forms.Select) else "form-control"


def library(user):
    return Document.objects.filter(course__in=managed_courses(user))


def with_outline_status(documents):
    latest = ProcessingJob.objects.filter(
        document_id=OuterRef("pk"), status=ProcessingJob.Status.SUCCEEDED,
    ).order_by("-pk")
    return documents.annotate(local_draft=Subquery(latest.values("processing_report__local")[:1]))


@login_required
@require_GET
def document_list(request):
    courses = managed_courses(request.user).only("code", "title")
    documents = library(request.user).select_related("course").defer("course__description", "error_message")
    query = request.GET.get("q", "").strip()
    course = request.GET.get("course", "")
    kind = request.GET.get("type", "")
    status = request.GET.get("status", "")
    if query:
        documents = documents.filter(
            Q(title__icontains=query) | Q(original_filename__icontains=query)
            | Q(course__code__icontains=query) | Q(course__title__icontains=query)
        )
    if course:
        if not course.isdecimal() or len(course) > 18:
            raise Http404
        documents = documents.filter(course_id=int(course))
    if kind:
        documents = documents.filter(document_type=kind)
    if status:
        documents = documents.filter(status=status)
    page = Paginator(documents.order_by("-uploaded_at", "-pk"), 12).get_page(request.GET.get("page"))
    return render(request, "courses/materials.html", {
        "page": page, "courses": courses, "types": Document.DocumentType.choices,
        "statuses": Document.Status.choices, "query": query, "course_filter": course,
        "kind": kind, "status": status, "cancel_url": reverse("accounts:dashboard"),
    })


def store_pdf(user, data):
    upload = data["file"]
    metadata = validate_pdf(upload)
    document = Document(
        uploaded_by=user, title=data["title"] or Document.DocumentType(data["document_type"]).label,
        document_type=data["document_type"],
        original_filename=metadata["original_filename"], file_hash=metadata["sha256"],
        file_size=metadata["file_size"], total_pages=metadata["page_count"],
    )
    drafts, warning, added = [], "", 0
    if document.document_type == Document.DocumentType.OUTLINE:
        try:
            drafts = basic_outline(upload)
        except ValidationError as error:
            warning = error.messages[0]
    try:
        with transaction.atomic():
            course = get_object_or_404(managed_courses(user).select_for_update(), pk=data["course"].pk)
            require_active_course(course)
            if document.document_type == Document.DocumentType.HANDOUT:
                existing = existing_handout(course, document.file_hash)
                if existing:
                    return existing, None, ""
                if retry_after("uploads", user.pk, settings.HANDOUTS_PER_DAY, 86400):
                    raise ValidationError("Daily upload limit reached. Please try again tomorrow.")
            elif document.document_type == Document.DocumentType.PAST_PAPER:
                existing = course.documents.select_for_update().filter(file_hash=document.file_hash).first()
                if existing:
                    if existing.document_type != Document.DocumentType.PAST_PAPER:
                        raise ValidationError("This PDF is saved as another material type.")
                    if existing.status == Document.Status.ARCHIVED:
                        existing.status = existing.status_before_archive or Document.Status.UPLOADED
                        existing.status_before_archive = ""
                        existing.save(update_fields=["status", "status_before_archive"])
                    return existing, None, ""
                if retry_after("uploads", user.pk, settings.HANDOUTS_PER_DAY, 86400):
                    raise ValidationError("Daily upload limit reached. Please try again tomorrow.")
            elif course.documents.filter(file_hash=document.file_hash).exists():
                raise ValidationError("This PDF already exists in this course. Check archived materials too.")
            document.course = course
            document.file.save(upload.name, upload, save=False)
            document.save(force_insert=True)
            if drafts:
                try:
                    with transaction.atomic():
                        added, _ = save_basic_outline(document, drafts)
                except ValidationError as error:
                    warning = error.messages[0]
    except Exception:
        if document.file:
            document.file.delete(save=False)
        raise
    return document, added, warning


def save_upload(request, form):
    if request.method == "POST" and form.is_valid():
        if (form.cleaned_data["document_type"] not in (Document.DocumentType.HANDOUT, Document.DocumentType.PAST_PAPER)
                and retry_after("uploads", request.user.pk, settings.HANDOUTS_PER_DAY, 86400)):
            form.add_error(None, "Daily upload limit reached. Please try again tomorrow.")
        else:
            try:
                document, added, warning = store_pdf(request.user, form.cleaned_data)
            except ValidationError as error:
                form.add_error("file", error)
            except IntegrityError:
                form.add_error(None, "The course or its materials changed. Check for a duplicate and retry.")
            except OSError:
                form.add_error(None, "Could not save the PDF in private storage. Please try again.")
            else:
                if form.cleaned_data["document_type"] == Document.DocumentType.PAST_PAPER:
                    if document.status == Document.Status.NEEDS_REVIEW:
                        return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{document.pk}")
                    if document.status in (Document.Status.UPLOADED, Document.Status.FAILED):
                        if not document.course.lectures.exists():
                            messages.info(request, "Past paper saved. Add lectures, then open this paper to generate solved examples.")
                        elif not settings.OPENAI_API_KEY:
                            messages.info(request, "Past paper saved. Configure OPENAI_API_KEY to generate solved examples.")
                        else:
                            from .views import generate_material
                            return generate_material(request, document.pk, enrich=True, upload_counted=added is not None)
                    else:
                        messages.info(request, "Opened the existing past paper.")
                    return redirect("courses:document_detail", pk=document.pk)
                if added is None:
                    messages.info(request, "Opened the saved PDF. No new copy was created.")
                    return redirect("courses:document_detail", pk=document.pk)
                if (document.document_type == Document.DocumentType.OUTLINE
                        and request.POST.get("generate") == "yes" and not warning):
                    from .views import generate_material
                    return generate_material(request, document.pk, enrich=False)
                if added:
                    label = "lecture" if added == 1 else "lectures"
                    messages.success(request, f"Outline uploaded. {added} {label} prepared locally. Select Create Content from Outline for OpenAI notes.")
                    return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{document.pk}")
                if warning:
                    messages.warning(request, f"PDF saved without adding lectures. {warning}")
                    return redirect("courses:document_detail", pk=document.pk)
                messages.success(request, "Material uploaded.")
                return redirect("courses:document_detail", pk=document.pk)
    return None


@login_required
@require_http_methods(["GET", "POST"])
def upload(request):
    courses = managed_courses(request.user)
    form = UploadForm(
        request.POST if request.method == "POST" else None, request.FILES or None,
        courses=courses, initial={
            "course": request.GET.get("course"),
            "document_type": request.GET.get("type", Document.DocumentType.HANDOUT),
        },
    )
    form.fields["document_type"].choices = [

        (value, label)

        for value, label in form.fields[
            "document_type"
        ].choices

        if value != Document.DocumentType.PPTX

    ]
    response = save_upload(request, form)
    if response is not None:
        return response
    return render(request, "courses/catalogue_form.html", {
        "form": form, "page_title": "Upload material", "submit_label": "Upload material",
        "form_description": "Past papers are sent as extracted text with lecture and topic titles to OpenAI for solved examples when lectures and API access are available. API charges may apply. Only upload papers you have permission to share.",
        "cancel_url": reverse("courses:document_list"),
    })


@login_required
@require_GET
def detail(request, pk):

    document = get_object_or_404(

        with_outline_status(library(request.user)).select_related(
            "course",
            "uploaded_by"
        ),

        pk=pk

    )

    can_enrich = (
        document.course.is_active and document.document_type != Document.DocumentType.OUTLINE
        and (document.status in (Document.Status.UPLOADED, Document.Status.FAILED)
             or (document.status == Document.Status.NEEDS_REVIEW and document.processing_version == "pptx-v1"))
        and document.course.lectures.exists()
    )
    if document.document_type == Document.DocumentType.PPTX:

        from .views import presentation_location

        presentation = get_object_or_404(

            LecturePresentation.objects.select_related(
                "lecture__course"
            ),

            document=document, lecture__course_id=document.course_id

        )

        return render(

            request,

            "courses/pptx_detail.html",

            {
                "document": document,
                "presentation": presentation,
                "lecture_url": presentation_location(presentation),
                "can_enrich": can_enrich,
            }

        )

    return render(

        request,

        "courses/material_detail.html",

        {
            "document": document,
            "can_enrich": can_enrich,
            "cancel_url": reverse(
                "courses:document_list"
            )
        }

    )


@login_required
@require_GET
@never_cache
@xframe_options_sameorigin
def serve(request, pk, download=False):

    document = get_object_or_404(
        library(request.user),
        pk=pk
    )

    try:

        file = document.file.open("rb")

    except (OSError, ValueError) as error:

        raise Http404(
            "Document unavailable"
        ) from error

    if document.document_type == Document.DocumentType.PPTX:

        content_type = (
            "application/vnd.ms-powerpoint" if document.original_filename.lower().endswith(".ppt")
            else "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        )

        download = True

    else:

        content_type = "application/pdf"

    response = FileResponse(

        file,

        content_type=content_type,

        as_attachment=download,

        filename=document.original_filename

    )

    response["X-Content-Type-Options"] = "nosniff"

    return response


def locked_document(user, pk):
    document = get_object_or_404(library(user).select_for_update().select_related("course"), pk=pk)
    require_active_course(document.course)
    return document


def busy(document):
    return document.status == Document.Status.PROCESSING or document.processing_jobs.filter(
        status__in=[ProcessingJob.Status.PENDING, ProcessingJob.Status.RUNNING],
    ).exists()


@login_required
@require_POST
@transaction.atomic
def archive(request, pk, restore=False):
    document = locked_document(request.user, pk)
    archived = document.status == Document.Status.ARCHIVED
    if busy(document):
        messages.error(request, "Wait for processing to finish before changing this material.")
    elif archived == restore:
        if restore:
            document.status = document.status_before_archive or Document.Status.UPLOADED
            document.status_before_archive = ""
        else:
            document.status_before_archive = document.status
            document.status = Document.Status.ARCHIVED
        document.save(update_fields=["status", "status_before_archive"])
        messages.success(request, "Material restored." if restore else "Material archived.")
        if not restore and request.POST.get("continue") == "delete":
            return redirect("courses:document_confirm_delete", pk=pk)
    return redirect("courses:document_detail", pk=pk)


@login_required
@require_GET
def confirm_delete(request, pk):
    document = get_object_or_404(library(request.user).select_related("course"), pk=pk)
    require_active_course(document.course)
    return render(request, "courses/material_delete.html", {
        "document": document, "busy": busy(document), "cancel_url": reverse("courses:document_list"),
    })


def remove_private_files(storage, names, request):
    """After commit, remove only files no longer referenced by any material."""
    failed = 0
    for batch in batched(dict.fromkeys(filter(None, names)), 500):
        shared = set(Document.objects.filter(file__in=batch).order_by().values_list("file", flat=True))
        for name in batch:
            if name in shared:
                continue
            try:
                storage.delete(name)
            except OSError:
                failed += 1
                logger.exception("Private material cleanup failed for %s", name)
    if failed:
        messages.warning(request, "Some uploaded files could not be removed from storage. Contact an administrator.")


@login_required
@require_POST
def delete(request, pk):
    try:
        with transaction.atomic():
            document = locked_document(request.user, pk)
            active = busy(document)
            if not active and document.status != Document.Status.ARCHIVED:
                messages.error(request, "Processing has finished. Archive this material before deleting it.")
            elif request.POST.get("confirm") != "delete":
                messages.error(request, "Confirm permanent deletion first.")
            else:
                storage, name = document.file.storage, document.file.name
                # The job rows cascade with the document. Their absence after commit
                # cancels workers, while a protected or rolled-back delete leaves them active.
                document.delete()
                transaction.on_commit(lambda: remove_private_files(storage, [name], request))
                messages.success(request, "Processing cancelled and material deleted." if active else "Material deleted.")
                return redirect("courses:document_list")
    except ProtectedError:
        messages.error(request, "This material has protected references and cannot be deleted.")
    return redirect("courses:document_detail", pk=pk)
@login_required
@require_http_methods(["GET", "POST"])
def pptx_upload(request):

    courses = managed_courses(
        request.user
    ).filter(is_active=True)

    if request.method == "POST":

        form = PowerPointUploadForm(

            request.POST,

            request.FILES,

            courses=courses

        )

        if form.is_valid():

            try:

                presentation, attached = save_pptx_presentation(

                    course=form.cleaned_data[
                        "course"
                    ],

                    uploaded_by=request.user,

                    uploaded_file=form.cleaned_data[
                        "presentation"
                    ],

                    lecture_number=form.cleaned_data[
                        "lecture_number"
                    ],

                    confirm_create_lecture=form.cleaned_data[
                        "confirm_create_lecture"
                    ],

                    lecture_title=form.cleaned_data[
                        "lecture_title"
                    ],

                    validation_result=form.pptx_result

                )

            except ValidationError as error:

                form.add_error(
                    None,
                    error.messages
                )

            except OSError:

                form.add_error(
                    None,
                    "Unable to save the presentation."
                )

            else:
                from .views import generate_material, presentation_location

                document = presentation.document
                if not attached:
                    if document.status == Document.Status.PROCESSING:
                        messages.info(request, "These slides are being processed.")
                        return redirect("courses:document_detail", pk=document.pk)
                    if document.status == Document.Status.NEEDS_REVIEW and document.processing_version != "pptx-v1":
                        return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{document.pk}")
                    if request.POST.get("merge") != "yes" or document.status == Document.Status.READY:
                        messages.info(request, f"Opened the existing slides for Lecture {presentation.lecture.number}.")
                        return redirect(presentation_location(presentation))

                if request.POST.get("merge") == "yes":
                    return generate_material(request, document.pk, enrich=True)

                count = presentation.total_slides
                label = "slide" if count == 1 else "slides"
                messages.success(
                    request,
                    f"Added {count} {label} to Lecture {presentation.lecture.number}."
                )
                return redirect(presentation_location(presentation))

    else:

        form = PowerPointUploadForm(

            courses=courses,

            initial={

                "course": request.GET.get(
                    "course", ""
                ),
                "lecture_number": request.GET.get("lecture_number", ""),

            }

        )

    return render(
        request,
        "courses/pptx_upload.html",
        {"form": form}
    )
