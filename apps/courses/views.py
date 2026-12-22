from django.conf import settings
from django.contrib import messages
from django.db.models import Count, F, Prefetch, Q
from django.db.models.deletion import ProtectedError
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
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
from apps.ingestion.models import MappingRevision, ProcessingJob
from apps.ingestion.services.handouts import (
    GENERATION_VERSIONS, OUTLINE_VERSION, fail, import_handout, process_pdf_job, start_outline_job,
)
from .duplication import copy_course, suggested_code
from .materials import remove_private_files
from .forms import (
    CourseForm,
    LectureForm,
    TopicForm,
)

from .models import (
    Course,
    Document,
    Lecture,
    LecturePresentation,
    Topic,
    normalize_title,
)

from .permissions import (
    managed_courses,
    require_active_course,
    require_teacher,
)


LECTURES_PER_PAGE = 10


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
    page = Paginator(courses.values("pk"), 20).get_page(request.GET.get("page"))
    # Limit the enrollment join to the courses on this page.
    page.object_list = courses.filter(pk__in=page.object_list).only("code", "title", "is_active").annotate(
        enrollment_count=Count(
            "students", filter=Q(students__profile__role=UserProfile.Role.STUDENT),
        ),
    ).order_by("code")

    return render(
        request,
        "courses/course_list.html",
        {
            "courses": page,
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


def prepare_reviews(course, handouts, page):
    """Keep the entire review visible and link to the correct catalogue page."""
    jobs = [job for document in handouts for job in document.review_jobs]
    if not jobs:
        return
    required = set()
    for job in jobs:
        job.lecture_ids = set(job.lecture_ids or [])
        job.topic_ids = set(job.topic_ids or [])
        job.parents = job.lecture_ids.union(job.affected_ids or [])
        required.update(job.parents)
    lectures = {item.pk: item for item in page}
    missing = required.difference(lectures)
    if missing:
        positions = {
            pk: index // page.paginator.per_page + 1
            for index, pk in enumerate(course.lectures.order_by("number").values_list("pk", flat=True))
            if pk in missing
        }
        topics = set().union(*(job.topic_ids for job in jobs))
        extra = course.lectures.filter(pk__in=missing).prefetch_related(
            Prefetch("topics", queryset=Topic.objects.filter(pk__in=topics)),
        )
        for lecture in extra:
            lecture.page_link = f"?page={positions.get(lecture.pk, 1)}"
            lectures[lecture.pk] = lecture
    for job in jobs:
        job.parents = sorted(
            (lectures[pk] for pk in job.parents if pk in lectures), key=lambda item: item.number,
        )


@login_required
@require_GET
def course_detail(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    decks = LecturePresentation.objects.filter(document__course=course).exclude(
        document__status=Document.Status.ARCHIVED,
    ).select_related("document").prefetch_related("slides").order_by("created_at", "pk")
    lectures = Paginator(course.lectures.order_by("number").prefetch_related(
        Prefetch("topics", queryset=Topic.objects.order_by("lecture_id", "sequence", "pk")),
        Prefetch("presentations", queryset=decks, to_attr="slide_decks"),
    ), LECTURES_PER_PAGE).get_page(request.GET.get("page"))
    handouts = course.documents.filter(processing_version__in=GENERATION_VERSIONS).exclude(
        status__in=["ready", "archived"]
    ).exclude(processing_version=OUTLINE_VERSION, status=Document.Status.UPLOADED)
    if course.is_active:
        handouts = handouts.prefetch_related(Prefetch(
            "processing_jobs", queryset=ProcessingJob.objects.filter(
                status="succeeded", document__status=Document.Status.NEEDS_REVIEW,
            ).only("document_id").annotate(
                lecture_ids=F("processing_report__lecture_ids"),
                affected_ids=F("processing_report__affected_ids"),
                topic_ids=F("processing_report__topic_ids"),
                skipped_pages=F("processing_report__skipped_pages"),
                local_draft=F("processing_report__local"),
            ).order_by("-pk")[:1], to_attr="review_jobs",
        ))
        prepare_reviews(course, handouts, lectures)

    return render(
        request,
        "courses/course_detail.html",
        {
            **handout_form_context(course),
            "lectures": lectures,
            "selected_deck": request.GET.get("presentation"),
            "handouts": handouts,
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
def create_outline_content(request, pk):
    document = get_object_or_404(
        Document.objects.filter(course__in=managed_courses(request.user)),
        pk=pk, document_type=Document.DocumentType.OUTLINE,
    )
    require_active_course(document.course)
    return generate_outline_response(request, document)


def generate_outline_response(request, document):
    pk = document.pk
    back = reverse("courses:course_outlines", args=[document.course_id])
    if retry_after("outline-generation", request.user.pk, settings.HANDOUTS_PER_DAY, 86400):
        messages.error(request, "Daily outline generation limit reached. Please try again tomorrow.")
        return redirect(back)
    try:
        job = start_outline_job(pk, request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect(back)
    except (Document.DoesNotExist, IntegrityError):
        messages.error(request, "The outline changed. Refresh the page before retrying.")
        return redirect(back)
    if job.status == ProcessingJob.Status.PENDING:
        messages.success(request, "Content generation queued. Refresh to check progress and review any additions.")
        return redirect(back)
    else:
        try:
            lectures, topics = process_pdf_job(job)
        except Exception as error:
            fail(job)
            if isinstance(error, ValidationError):
                messages.error(request, error.messages[0])
            elif isinstance(error, (OpenAIError, SchemaError, OSError, IntegrityError, Course.DoesNotExist)):
                messages.error(request, "Generation failed. Check the PDF, API access and quota before retrying.")
            else:
                raise
            return redirect(back)
        if not (lectures or topics):
            messages.info(request, "All identified lectures and topics already exist. No changes made.")
            return redirect(back)
        messages.success(request, f"OpenAI notes ready for review. {lectures} lecture{'s' if lectures != 1 else ''} "
                                  f"and {topics} topic{'s' if topics != 1 else ''} pending approval.")
    return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{pk}")


@login_required
@require_POST
@transaction.atomic
def approve_handout(request, course_id, document_id):
    course = get_object_or_404(managed_courses(request.user).select_for_update(), pk=course_id)
    require_active_course(course)
    document = get_object_or_404(
        course.documents.select_for_update(), pk=document_id,
        processing_version__in=GENERATION_VERSIONS, status=Document.Status.NEEDS_REVIEW,
    )
    job = document.processing_jobs.filter(status="succeeded").order_by("-pk").first()
    if not job or (document.processing_version == OUTLINE_VERSION and request.POST.get("job") != str(job.pk)):
        messages.error(request, "This review is out of date. Review the latest content before approving.")
        return redirect("courses:course_detail", course_id=course.pk)
    if document.processing_version == OUTLINE_VERSION and request.POST.get("reviewed") != "yes":
        messages.error(request, "Confirm that you reviewed the outline additions before approving.")
        return redirect(reverse("courses:course_detail", args=[course.pk]) + f"#review-{document.pk}")
    report = job.processing_report
    lectures = course.lectures.filter(pk__in=report["lecture_ids"])
    lectures.update(is_verified=True)
    if "topic_ids" in report:
        Topic.objects.filter(lecture__course=course, pk__in=report["topic_ids"]).update(is_verified=True)
    else:
        # Existing handout jobs recorded only the lectures they created.
        Topic.objects.filter(lecture__in=lectures).update(is_verified=True)
    document.approved_by = request.user
    document.approved_at = timezone.now()
    document.status = Document.Status.READY
    document.save(update_fields=["approved_by", "approved_at", "status"])
    messages.success(request, "Outline content approved." if document.processing_version == OUTLINE_VERSION else "Handout approved.")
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


def lecture_location(course, lecture):
    url = reverse("courses:course_detail", args=[course.pk])
    if lecture.number <= LECTURES_PER_PAGE:
        return url
    earlier = course.lectures.filter(number__lt=lecture.number).count()
    page = earlier // LECTURES_PER_PAGE + 1
    return f"{url}?page={page}#lecture-{lecture.pk}" if page > 1 else url


def presentation_location(presentation):
    lecture = presentation.lecture
    url = lecture_location(lecture.course, lecture).split("#")[0]
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}presentation={presentation.pk}#presentation-{presentation.pk}"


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

                return redirect(lecture_location(course, lecture))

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

                return redirect(lecture_location(course, lecture))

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
            "cancel_url": lecture_location(course, lecture),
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

                return redirect(lecture_location(course, lecture))

    else:

        form = TopicForm(lecture=lecture)

    return render(
        request,
        "courses/catalogue_form.html",
        {
            "form": form,
            "page_title": "Create Topic",
            "submit_label": "Create Topic",
            "cancel_url": lecture_location(course, lecture),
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

                return redirect(lecture_location(course, lecture))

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
            "cancel_url": lecture_location(course, lecture),
        },
    )
# ==========================================
# Delete Course
# ==========================================

@login_required
@require_POST
def course_delete(request, course_id):
    try:
        with transaction.atomic():
            course = get_object_or_404(managed_courses(request.user).select_for_update(), pk=course_id)
            course_code = course.code
            document_files = list(
                course.documents.select_for_update().order_by("pk").values_list("file", flat=True)
            )
            # Revisions protect segments, and documents protect the course.
            # Scope ownership through the source document before cascading.
            MappingRevision.objects.filter(
                segment__page__document__course=course,
            ).delete()
            course.documents.all().delete()
            course.delete()

            storage = Document._meta.get_field("file").storage
            transaction.on_commit(lambda: remove_private_files(storage, document_files, request))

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

    return redirect(lecture_location(course, lecture))
