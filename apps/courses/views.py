from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
)

from openai import OpenAIError, RateLimitError
from pydantic import ValidationError as SchemaError

from apps.accounts.limits import retry_after
from apps.accounts.models import UserProfile
from apps.ingestion.services.handouts import HANDOUT_VERSION, import_handout
from .duplication import copy_course, suggested_code
from .forms import (
    CourseForm,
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

    courses = managed_courses(request.user).annotate(
        enrollment_count=Count(
            "students", filter=Q(students__profile__role=UserProfile.Role.STUDENT),
        ),
    )

    return render(
        request,
        "courses/course_list.html",
        {
            "courses": courses,
        },
    )


def handout_form_context(course):
    return {
        "course": course,
        "queued_uploads": settings.HANDOUT_QUEUE,
        "pdf_max_mb": settings.PDF_MAX_SIZE_MB,
        "pdf_max_pages": settings.PDF_MAX_PAGES,
    }


@login_required
@require_GET
def document_upload(request, course_id):
    course = get_managed_course(request.user, course_id)
    require_active_course(course)
    return render(request, "courses/handout_upload.html", handout_form_context(course))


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

    return render(
        request,
        "courses/course_detail.html",
        {
            **handout_form_context(course),
            "lectures": lectures,
            "handouts": course.documents.filter(processing_version=HANDOUT_VERSION).exclude(
                status__in=["ready", "archived"]
            ).prefetch_related("processing_jobs"),
        },
    )


@login_required
@require_POST
def upload_handout(request, course_id):
    course = get_managed_course(request.user, course_id)
    require_active_course(course)
    wait = retry_after("uploads", request.user.pk, settings.HANDOUTS_PER_DAY, 86400)
    if wait:
        messages.error(request, "Daily handout limit reached. Please try again tomorrow.")
        return redirect("courses:course_detail", course_id=course.pk)
    try:
        result = import_handout(course, request.user, request.FILES.get("handout"))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    except RateLimitError as error:
        if error.code in {"credit_balance_exhausted", "insufficient_quota"}:
            messages.error(request, "OpenAI API credits or quota are exhausted. Ask the account owner to check API billing before retrying.")
        else:
            messages.error(request, "OpenAI's request limit was reached. Wait a moment and try again.")
    except (OpenAIError, SchemaError):
        messages.error(request, "OpenAI could not generate the outline. Check the API key, model and quota, then retry.")
    except (IntegrityError, Course.DoesNotExist):
        messages.error(request, "The course changed during generation. Check the course before retrying.")
        return redirect("courses:course_list")
    except OSError:
        messages.error(request, "The handout could not be saved. Check private storage.")
    else:
        if result is None:
            messages.success(request, "Handout queued. Refresh this page to check progress.")
            return redirect("courses:course_detail", course_id=course.pk)
        lectures, topics = result
        messages.success(request, f"Ready for review: {lectures} lecture{'s' if lectures != 1 else ''} and {topics} topic{'s' if topics != 1 else ''}.")
    return redirect("courses:course_detail", course_id=course.pk)


@login_required
@require_POST
@transaction.atomic
def approve_handout(request, course_id, document_id):
    course = get_object_or_404(managed_courses(request.user).select_for_update(), pk=course_id)
    require_active_course(course)
    document = get_object_or_404(
        course.documents.select_for_update(), pk=document_id,
        processing_version=HANDOUT_VERSION, status=Document.Status.NEEDS_REVIEW,
    )
    job = get_object_or_404(document.processing_jobs, status="succeeded")
    ids = job.processing_report["lecture_ids"]
    lectures = course.lectures.filter(pk__in=ids)
    lectures.update(is_verified=True)
    Topic.objects.filter(lecture__in=lectures).update(is_verified=True)
    document.approved_by = request.user
    document.approved_at = timezone.now()
    document.status = Document.Status.READY
    document.save(update_fields=["approved_by", "approved_at", "status"])
    messages.success(request, "Handout approved.")
    return redirect("courses:course_detail", course_id=course.pk)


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
def course_duplicate(request, course_id):
    source = get_managed_course(request.user, course_id)
    require_active_course(source)
    if request.method == "POST":
        form = CourseForm(request.POST)
        if form.is_valid():
            try:
                course = copy_course(source, form.save(commit=False), request.user)
            except IntegrityError:
                form.add_error(None, "Could not copy the course. Check the course code and try again.")
            else:
                messages.success(request, f"Created {course.code} from {source.code}.")
                return redirect("courses:course_detail", course_id=course.pk)
    else:
        form = CourseForm(initial={
            "code": suggested_code(source.code),
            "title": f"Copy of {source.title}"[:Course._meta.get_field("title").max_length],
            "description": source.description,
        })
    return render(request, "courses/catalogue_form.html", {
        "form": form,
        "page_title": f"Duplicate {source.code}",
        "form_description": (
            "The new course will have independent copies of all lectures and topics. "
            "Uploaded files and processing history will stay with the original course."
        ),
        "submit_label": "Duplicate Course",
        "cancel_url": reverse("courses:course_list"),
    })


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
