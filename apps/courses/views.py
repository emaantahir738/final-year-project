import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.core.paginator import Paginator
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.decorators import teacher_required
from apps.accounts.models import UserProfile
from apps.ingestion.models import Job
from apps.ingestion.services.jobs import enqueue_handout_extraction, retry_failed_extraction

from .forms import CatalogueImportForm, CourseForm, DocumentUploadForm, LectureForm, SegmentReviewForm, TopicForm
from .models import Course, Document, Lecture, PageSegment, Topic
from .services import (
    approve_document,
    exclude_segment,
    import_catalogue,
    retire_document,
    restore_segment,
    save_segment_review,
    set_course_active,
    upload_document,
    verify_segment,
    eligible_segments,
)
logger = logging.getLogger(__name__)


def _show_errors(request, exc):
    errors = exc.messages if isinstance(exc, ValidationError) else ["The requested change conflicts with existing records."]
    for error in errors:
        messages.error(request, error)


@teacher_required
@require_GET
def course_list(request):
    courses = Course.objects.annotate(
        lecture_count=Count("lectures", distinct=True),
        topic_count=Count("lectures__topics", distinct=True),
        document_count=Count("documents", distinct=True),
        ready_count=Count("documents", filter=Q(documents__status=Document.Status.READY), distinct=True),
    )
    return render(request, "courses/course_list.html", {"courses": courses})


@teacher_required
@require_http_methods(["GET", "POST"])
def course_form(request, course_id=None):
    instance = get_object_or_404(Course, pk=course_id) if course_id else None
    form = CourseForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        if instance and (instance.lectures.exists() or instance.documents.exists()) and form.cleaned_data["code"] != instance.code:
            form.add_error("code", "Course code cannot change after lectures or documents have been added.")
        else:
            try:
                with transaction.atomic():
                    course = form.save()
            except IntegrityError:
                form.add_error("code", "A course with this code already exists.")
            else:
                logger.info("Course saved", extra={"course_id": course.pk, "actor_id": request.user.pk})
                messages.success(request, "Course saved.")
                return redirect("courses:course_list")
    return render(request, "courses/course_form.html", {"form": form, "course": instance})


@teacher_required
@require_POST
def course_activation(request, course_id, active):
    course = get_object_or_404(Course, pk=course_id)
    try:
        set_course_active(course.pk, active)
    except IntegrityError:
        messages.error(request, "The active course could not be changed.")
    else:
        messages.success(request, f"{course.code} {'activated' if active else 'deactivated'}.")
    return redirect("courses:course_list")


@teacher_required
@require_GET
def lecture_list(request):
    lectures = Lecture.objects.select_related("course").annotate(
        topic_count=Count("topics", distinct=True), content_count=Count("page_segments", distinct=True)
    )
    course_id = request.GET.get("course")
    if course_id:
        lectures = lectures.filter(course_id=course_id)
    return render(request, "courses/lecture_list.html", {"lectures": lectures, "courses": Course.objects.all()})


@teacher_required
@require_http_methods(["GET", "POST"])
def lecture_form(request, lecture_id=None):
    instance = get_object_or_404(Lecture, pk=lecture_id) if lecture_id else None
    form = LectureForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        changed_metadata = instance and (instance.number != form.cleaned_data["number"] or instance.title != form.cleaned_data["title"])
        if instance and instance.course_id != form.cleaned_data["course"].pk and (instance.topics.exists() or instance.page_segments.exists()):
            form.add_error("course", "A lecture with dependent content cannot be moved.")
        else:
            try:
                with transaction.atomic():
                    saved = form.save()
                    if changed_metadata:
                        _invalidate_verified_segments(saved.page_segments.select_related("document"))
            except IntegrityError:
                form.add_error("number", "That lecture number already exists in this course.")
            except ValidationError as exc:
                _show_errors(request, exc)
            else:
                logger.info("Lecture saved", extra={"lecture_id": saved.pk, "actor_id": request.user.pk})
                messages.success(request, "Lecture saved.")
                return redirect("courses:lecture_list")
    return render(request, "courses/lecture_form.html", {"form": form, "lecture": instance})


def _invalidate_verified_segments(segments):
    document_ids = set(segments.filter(verified_at__isnull=False).values_list("document_id", flat=True))
    now = timezone.now()
    segments.update(verified_by=None, verified_at=None, updated_at=now)
    Document.objects.filter(pk__in=document_ids, status=Document.Status.READY).update(
        status=Document.Status.NEEDS_REVIEW, updated_at=now
    )


@teacher_required
@require_GET
def topic_list(request):
    topics = Topic.objects.select_related("lecture__course").all()
    courses = Course.objects.all()
    lectures = Lecture.objects.select_related("course").all()
    if request.GET.get("course"):
        topics = topics.filter(lecture__course_id=request.GET["course"])
        lectures = lectures.filter(course_id=request.GET["course"])
    if request.GET.get("lecture"):
        topics = topics.filter(lecture_id=request.GET["lecture"])
    if request.GET.get("q"):
        topics = topics.filter(Q(name__icontains=request.GET["q"]) | Q(keywords__icontains=request.GET["q"]))
    return render(request, "courses/topic_list.html", {"topics": topics, "courses": courses, "lectures": lectures})


@teacher_required
@require_http_methods(["GET", "POST"])
def topic_form(request, topic_id=None):
    instance = get_object_or_404(Topic, pk=topic_id) if topic_id else None
    old_values = (instance.name, instance.slug, instance.keywords) if instance else None
    form = TopicForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        if instance and instance.lecture_id != form.cleaned_data["lecture"].pk and instance.page_segments.exists():
            form.add_error("lecture", "A topic with associated content cannot be moved.")
        else:
            try:
                with transaction.atomic():
                    topic = form.save()
                    if instance and old_values != (topic.name, topic.slug, topic.keywords):
                        _invalidate_verified_segments(topic.page_segments.select_related("document"))
            except IntegrityError:
                form.add_error("slug", "That topic slug already exists in this lecture.")
            except ValidationError as exc:
                _show_errors(request, exc)
            else:
                logger.info("Topic saved", extra={"topic_id": topic.pk, "actor_id": request.user.pk})
                messages.success(request, "Topic saved.")
                return redirect("courses:topic_list")
    return render(request, "courses/topic_form.html", {"form": form, "topic": instance})


@teacher_required
@require_http_methods(["GET", "POST"])
def catalogue_import(request):
    form = CatalogueImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            lecture_count, topic_count = import_catalogue(
                form.cleaned_data["csv_file"], form.cleaned_data["course"], request.user
            )
        except ValidationError as exc:
            _show_errors(request, exc)
        except IntegrityError:
            messages.error(request, "The catalogue changed during import; no rows were imported. Please review and retry.")
        else:
            messages.success(request, f"Catalogue imported: {lecture_count} lectures and {topic_count} topics processed.")
            return redirect("courses:lecture_list")
    return render(request, "courses/catalogue_import.html", {"form": form})


@login_required
@require_GET
def student_catalogue(request):
    profile = getattr(request.user, "profile", None)
    if not profile or profile.role not in (UserProfile.Role.STUDENT, UserProfile.Role.TEACHER):
        raise PermissionDenied
    course = Course.objects.filter(active=True).prefetch_related("lectures__topics").first()
    segments = eligible_segments(course=course) if course else []
    return render(request, "courses/student_catalogue.html", {"course": course, "approved_segments": segments})


@teacher_required
@require_GET
def document_list(request):
    documents = Document.objects.select_related("course", "uploaded_by")
    for field in ("course", "kind", "status"):
        value = request.GET.get(field)
        if value:
            documents = documents.filter(**{field: value})
    return render(request, "courses/document_list.html", {
        "documents": documents,
        "courses": Course.objects.all(),
        "kinds": Document.Kind.choices,
        "statuses": Document.Status.choices,
    })


@teacher_required
@require_http_methods(["GET", "POST"])
def document_upload(request):
    form = DocumentUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            document = upload_document(
                form.cleaned_data["file"], form.cleaned_data["course"], form.cleaned_data["kind"], request.user
            )
        except ValidationError as exc:
            _show_errors(request, exc)
        except OSError:
            logger.exception("Document upload storage failure")
            messages.error(request, "The document could not be saved to private storage.")
        else:
            messages.success(request, "PDF uploaded and stored privately.")
            return redirect("courses:document_detail", document_id=document.pk)
    return render(request, "courses/document_upload.html", {"form": form})


@teacher_required
@require_GET
def document_detail(request, document_id):
    document = get_object_or_404(Document.objects.select_related("course", "uploaded_by"), pk=document_id)
    job = Job.objects.filter(payload__document_id=document.pk).order_by("-created_at").first()
    return render(request, "courses/document_detail.html", {"document": document, "job": job})


@teacher_required
@require_POST
def extract_document(request, document_id):
    get_object_or_404(Document, pk=document_id)
    try:
        job = enqueue_handout_extraction(request.user, document_id)
    except ValidationError as exc:
        _show_errors(request, exc)
        return redirect("courses:document_detail", document_id=document_id)
    messages.success(request, "Extraction job queued. Start the local worker to process it.")
    return redirect("ingestion:job_detail", job_id=job.pk)


@teacher_required
@require_POST
def retry_document(request, document_id):
    get_object_or_404(Document, pk=document_id)
    try:
        job = retry_failed_extraction(request.user, document_id)
    except ValidationError as exc:
        _show_errors(request, exc)
        return redirect("courses:document_detail", document_id=document_id)
    messages.success(request, "A new extraction attempt was queued.")
    return redirect("ingestion:job_detail", job_id=job.pk)


@teacher_required
@require_POST
def document_retire(request, document_id):
    get_object_or_404(Document, pk=document_id)
    retire_document(document_id, request.user)
    messages.success(request, "Document retired. It remains available for administrative records only.")
    return redirect("courses:document_detail", document_id=document_id)


@teacher_required
@require_GET
def segment_list(request, document_id):
    document = get_object_or_404(Document, pk=document_id)
    segments = Paginator(
        document.segments.select_related("lecture", "topic", "verified_by").order_by("page_number", "segment_number"),
        25,
    ).get_page(request.GET.get("page"))
    return render(request, "courses/segment_list.html", {"document": document, "segments": segments})


@teacher_required
@require_http_methods(["GET", "POST"])
def segment_edit(request, document_id, segment_id):
    document = get_object_or_404(Document, pk=document_id)
    segment = get_object_or_404(PageSegment, pk=segment_id, document=document)
    form = SegmentReviewForm(request.POST or None, instance=segment, document=document)
    if request.method == "POST" and form.is_valid():
        try:
            save_segment_review(segment, **form.cleaned_data)
        except ValidationError as exc:
            _show_errors(request, exc)
        else:
            messages.success(request, "Segment changes saved; previous verification was cleared if content changed.")
            return redirect("courses:segment_list", document_id=document.pk)
    return render(request, "courses/segment_form.html", {"form": form, "document": document, "segment": segment})


@teacher_required
@require_POST
def segment_verify(request, document_id, segment_id):
    get_object_or_404(PageSegment, pk=segment_id, document_id=document_id)
    try:
        verify_segment(segment_id, request.user)
    except ValidationError as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "Segment verified.")
    return redirect("courses:segment_list", document_id=document_id)


@teacher_required
@require_POST
def segment_exclude(request, document_id, segment_id):
    get_object_or_404(PageSegment, pk=segment_id, document_id=document_id)
    reason = request.POST.get("reason", "")
    try:
        exclude_segment(segment_id, request.user, reason)
    except ValidationError as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "Segment excluded from student material.")
    return redirect("courses:segment_list", document_id=document_id)


@teacher_required
@require_POST
def segment_restore(request, document_id, segment_id):
    get_object_or_404(PageSegment, pk=segment_id, document_id=document_id)
    try:
        restore_segment(segment_id, request.user)
    except ValidationError as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "Segment restored for review.")
    return redirect("courses:segment_list", document_id=document_id)


@teacher_required
@require_POST
def document_ready(request, document_id):
    try:
        approve_document(document_id, request.user)
    except ValidationError as exc:
        _show_errors(request, exc)
    else:
        messages.success(request, "Document approved for student access.")
    return redirect("courses:document_detail", document_id=document_id)


@login_required
@require_GET
def source_page(request, document_id, page_number):
    profile = getattr(request.user, "profile", None)
    if not profile or profile.role not in (UserProfile.Role.STUDENT, UserProfile.Role.TEACHER):
        raise PermissionDenied
    document = get_object_or_404(Document.objects.select_related("course"), pk=document_id)
    if document.kind != Document.Kind.HANDOUT or document.status == Document.Status.RETIRED:
        raise Http404
    if profile.role == UserProfile.Role.STUDENT and (
        document.status != Document.Status.READY or not document.course.active
    ):
        raise Http404
    if page_number < 1 or page_number > document.page_count:
        raise Http404
    if profile.role == UserProfile.Role.STUDENT:
        segments = eligible_segments(course=document.course).filter(
            document=document, page_number=page_number
        )
    else:
        segments = document.segments.filter(page_number=page_number).select_related("lecture", "topic")
    if not segments.exists():
        raise Http404
    return render(request, "courses/source_page.html", {
        "document": document,
        "page_number": page_number,
        "segments": segments,
    })
