
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.http import FileResponse, Http404
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
)

from .forms import (
    CourseForm,
    DocumentUploadForm,
    LectureForm,
    TopicForm,
)

from .models import (
    Course,
    Document,
    Lecture,
    Topic,
    normalize_title,
)

from .permissions import (
    managed_courses,
    require_active_course,
    require_teacher,
)

from .services.documents import upload_document


logger = logging.getLogger(__name__)



def get_managed_course(user, course_id):

    return get_object_or_404(
        managed_courses(user),
        pk=course_id,
    )


def save_catalogue_object(form, instance):

    try:

        with transaction.atomic():

            instance.full_clean()
            instance.save()

        return True

    except ValidationError as error:

        form.add_error(None, error.messages)

    except IntegrityError:

        form.add_error(
            None,
            "The record conflicts with existing data."
        )

    return False


# ==========================================
# Course Management
# ==========================================


@login_required
@require_GET
def course_list(request):

    courses = managed_courses(request.user)

    return render(
        request,
        "courses/course_list.html",
        {
            "courses": courses,
        },
    )


@login_required
@require_GET
def course_detail(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    lectures = course.lectures.prefetch_related(
        "topics"
    )

    documents = course.documents.all().order_by(
        "-uploaded_at"
    )

    return render(
        request,
        "courses/course_detail.html",
        {
            "course": course,
            "lectures": lectures,
            "documents": documents,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def course_create(request):

    require_teacher(request.user)

    if request.method == "POST":

        form = CourseForm(request.POST)

        if form.is_valid():

            course = form.save(commit=False)

            course.created_by = request.user

            if save_catalogue_object(form, course):

                messages.success(
                    request,
                    "Course created successfully."
                )

                return redirect(
                    "courses:course_detail",
                    course_id=course.pk,
                )

    else:

        form = CourseForm()

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Create Course",
            "submit_label": "Create Course",
            "cancel_url": reverse(
                "courses:course_list"
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def course_edit(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    if request.method == "POST":

        form = CourseForm(
            request.POST,
            instance=course,
        )

        if form.is_valid():

            course = form.save(commit=False)

            if save_catalogue_object(form, course):

                messages.success(
                    request,
                    "Course updated successfully."
                )

                return redirect(
                    "courses:course_detail",
                    course_id=course.pk,
                )

    else:

        form = CourseForm(instance=course)

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Edit Course",
            "submit_label": "Save Changes",
            "cancel_url": reverse(
                "courses:course_detail",
                args=[course.pk],
            ),
        },
    )


@login_required
@require_POST
def course_set_active(request, course_id, active):

    course = get_managed_course(
        request.user,
        course_id,
    )

    course.is_active = active

    course.save(
        update_fields=[
            "is_active",
            "updated_at",
        ]
    )

    if active:

        messages.success(
            request,
            "Course restored successfully."
        )

    else:

        messages.success(
            request,
            "Course archived successfully."
        )

    return redirect("courses:course_list")


# ==========================================
# Lecture Management
# ==========================================


@login_required
@require_http_methods(["GET", "POST"])
def lecture_create(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    if request.method == "POST":

        form = LectureForm(
            request.POST,
            course=course,
        )

        if form.is_valid():

            lecture = form.save(commit=False)

            lecture.course = course

            lecture.discovery_source = (
                Lecture.DiscoverySource.MANUAL
            )

            lecture.is_verified = True

            if save_catalogue_object(form, lecture):

                messages.success(
                    request,
                    "Lecture created successfully."
                )

                return redirect(
                    "courses:course_detail",
                    course_id=course.pk,
                )

    else:

        form = LectureForm(course=course)

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Create Lecture",
            "submit_label": "Create Lecture",
            "cancel_url": reverse(
                "courses:course_detail",
                args=[course.pk],
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def lecture_edit(request, course_id, lecture_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    lecture = get_object_or_404(
        Lecture,
        pk=lecture_id,
        course=course,
    )

    if request.method == "POST":

        form = LectureForm(
            request.POST,
            instance=lecture,
            course=course,
        )

        if form.is_valid():

            lecture = form.save(commit=False)

            lecture.is_verified = True

            if save_catalogue_object(form, lecture):

                messages.success(
                    request,
                    "Lecture updated successfully."
                )

                return redirect(
                    "courses:course_detail",
                    course_id=course.pk,
                )

    else:

        form = LectureForm(
            instance=lecture,
            course=course,
        )

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Edit Lecture",
            "submit_label": "Save Changes",
            "cancel_url": reverse(
                "courses:course_detail",
                args=[course.pk],
            ),
        },
    )


# ==========================================
# Topic Management
# ==========================================


@login_required
@require_http_methods(["GET", "POST"])
def topic_create(request, course_id, lecture_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    lecture = get_object_or_404(
        Lecture,
        pk=lecture_id,
        course=course,
    )

    if request.method == "POST":

        form = TopicForm(
            request.POST,
            lecture=lecture,
        )

        if form.is_valid():

            topic = form.save(commit=False)

            topic.lecture = lecture

            topic.normalized_title = normalize_title(
                topic.title
            )

            topic.discovery_source = (
                Topic.DiscoverySource.MANUAL
            )

            topic.is_verified = True

            if save_catalogue_object(form, topic):

                messages.success(
                    request,
                    "Topic created successfully."
                )

                return redirect(
                    "courses:course_detail",
                    course_id=course.pk,
                )

    else:

        form = TopicForm(lecture=lecture)

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Create Topic",
            "submit_label": "Create Topic",
            "cancel_url": reverse(
                "courses:course_detail",
                args=[course.pk],
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def topic_edit(
    request,
    course_id,
    lecture_id,
    topic_id,
):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    lecture = get_object_or_404(
        Lecture,
        pk=lecture_id,
        course=course,
    )

    topic = get_object_or_404(
        Topic,
        pk=topic_id,
        lecture=lecture,
    )

    if request.method == "POST":

        form = TopicForm(
            request.POST,
            instance=topic,
            lecture=lecture,
        )

        if form.is_valid():

            topic = form.save(commit=False)

            topic.normalized_title = normalize_title(
                topic.title
            )

            topic.is_verified = True

            if save_catalogue_object(form, topic):

                messages.success(
                    request,
                    "Topic updated successfully."
                )

                return redirect(
                    "courses:course_detail",
                    course_id=course.pk,
                )

    else:

        form = TopicForm(
            instance=topic,
            lecture=lecture,
        )

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Edit Topic",
            "submit_label": "Save Changes",
            "cancel_url": reverse(
                "courses:course_detail",
                args=[course.pk],
            ),
        },
    )
# ==========================================
# Delete Course
# ==========================================

@login_required
@require_POST
def course_delete(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    course_code = course.code

    try:
        with transaction.atomic():
            course.delete()

        messages.success(
            request,
            f"Course {course_code} deleted successfully."
        )

    except ProtectedError:
        messages.error(
            request,
            "Cannot delete this course because it "
            "contains protected documents or content."
        )

    return redirect("courses:course_list")


# ==========================================
# Delete Lecture
# ==========================================

@login_required
@require_POST
def lecture_delete(request, course_id, lecture_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    lecture = get_object_or_404(
        Lecture,
        pk=lecture_id,
        course=course,
    )

    lecture_number = lecture.number

    try:
        with transaction.atomic():
            lecture.delete()

        messages.success(
            request,
            f"Lecture {lecture_number} deleted successfully."
        )

    except ProtectedError:
        messages.error(
            request,
            "Cannot delete this lecture because it "
            "contains protected content."
        )

    return redirect(
        "courses:course_detail",
        course_id=course.pk,
    )


# ==========================================
# Delete Topic
# ==========================================

@login_required
@require_POST
def topic_delete(request, course_id, lecture_id, topic_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    lecture = get_object_or_404(
        Lecture,
        pk=lecture_id,
        course=course,
    )

    topic = get_object_or_404(
        Topic,
        pk=topic_id,
        lecture=lecture,
    )

    topic_title = topic.title

    try:
        with transaction.atomic():
            topic.delete()

        messages.success(
            request,
            f"Topic '{topic_title}' deleted successfully."
        )

    except ProtectedError:
        messages.error(
            request,
            "Cannot delete this topic because it "
            "contains protected content."
        )

    return redirect(
        "courses:course_detail",
        course_id=course.pk,
    )
@login_required
@require_GET
def document_list(request):

    courses = managed_courses(request.user)

    documents = Document.objects.filter(
        course__in=courses,
    ).select_related(
        "course",
        "uploaded_by",
    ).order_by(
        "-uploaded_at",
    )

    return render(
        request,
        "courses/document_list.html",
        {
            "documents": documents,
            "courses": courses.filter(is_active=True),
        },
    )
@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def document_upload(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    require_active_course(course)

    if request.method == "POST":

        form = DocumentUploadForm(
            request.POST,
            request.FILES,
        )

        if form.is_valid():

            try:

                document = upload_document(
                    course=course,
                    uploaded_file=form.cleaned_data["file"],
                    user=request.user,
                )

            except ValidationError as error:

                form.add_error(
                    "file",
                    error.messages,
                )

            except (OSError, DatabaseError):

                logger.exception(
                    "Document upload failed for course %s",
                    course.pk,
                )

                form.add_error(
                    None,
                    "The document could not be saved. "
                    "Please try again.",
                )

            else:

                messages.success(
                    request,
                    "PDF uploaded successfully. "
                    "The processing job has been created."
                )

                return redirect(
                    "courses:document_detail",
                    course_id=course.pk,
                    document_id=document.pk,
                )

    else:

        form = DocumentUploadForm()

    return render(
        request,
        "courses/document_upload.html",
        {
            "form": form,
            "course": course,
            "max_size_mb": settings.PDF_MAX_SIZE_MB,
            "max_pages": settings.PDF_MAX_PAGES,
        },
    )
@login_required
@require_GET
def document_detail(
    request,
    course_id,
    document_id,
):

    course = get_managed_course(
        request.user,
        course_id,
    )

    document = get_object_or_404(
        Document,
        pk=document_id,
        course=course,
    )

    latest_job = document.processing_jobs.order_by(
        "-created_at"
    ).first()

    return render(
        request,
        "courses/document_detail.html",
        {
            "course": course,
            "document": document,
            "job": latest_job,
        },
    )
@login_required
@require_GET
@never_cache
def document_download(
    request,
    course_id,
    document_id,
):

    course = get_managed_course(
        request.user,
        course_id,
    )

    document = get_object_or_404(
        Document,
        pk=document_id,
        course=course,
    )

    if not document.file.name:

        raise Http404(
            "The requested PDF is unavailable."
        )

    try:

        pdf_file = document.file.open("rb")

    except OSError as error:

        raise Http404(
            "The requested PDF is unavailable."
        ) from error

    response = FileResponse(
        pdf_file,
        as_attachment=True,
        filename=document.original_filename,
        content_type="application/pdf",
    )

    response["X-Content-Type-Options"] = "nosniff"

    return response