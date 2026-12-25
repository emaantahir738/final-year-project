from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q, prefetch_related_objects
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
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
)

from openai import OpenAIError, RateLimitError
from pydantic import ValidationError as SchemaError

from apps.accounts.decorators import student_required
from apps.accounts.limits import retry_after
from apps.ingestion.models import MappingRevision, ProcessingJob
from apps.ingestion.services.handouts import (
    GENERATION_VERSIONS, OUTLINE_VERSION, ENRICH_VERSION, JobCancelled, fail, import_handout, process_pdf_job, start_material_job,
)
from apps.ingestion.services.enrichment import apply_proposals, proposal_digest, review_proposals
from apps.ingestion.services.english import require_english
from apps.ingestion.services.outline_alignment import apply_plan
from . import enrollments
from .duplication import copy_course, suggested_code
from .materials import remove_private_files
from .forms import (
    CourseForm,
    CourseJoinKeyForm,
    EnrollmentForm,
    JoinCourseForm,
    LectureForm,
    TopicForm,
)

from .models import (
    Course,
    CourseEnrollment,
    CourseJoinKey,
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
STUDENT_COURSES_PER_PAGE = 12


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
    courses = managed_courses(request.user).only("code", "title", "is_active")
    page = Paginator(courses, 20).get_page(request.GET.get("page"))
    return render(request, "courses/course_list.html", {"courses": page})


@login_required
@require_GET
def enrollment_management(request):
    courses = managed_courses(request.user)
    query = request.GET.get("q", "").strip()[:120]
    for term in query.split():
        courses = courses.filter(Q(code__icontains=term) | Q(title__icontains=term) | Q(join_id__icontains=term))
    page = Paginator(courses.values("pk"), 20).get_page(request.GET.get("page"))
    # Limit the enrollment join to the courses on this page.
    page.object_list = courses.filter(pk__in=page.object_list).only("code", "title", "is_active", "capacity", "join_id").annotate(
        joining_enabled=Exists(CourseJoinKey.objects.filter(course_id=OuterRef("pk"))),
        enrollment_count=Count(
            "enrollments", filter=Q(enrollments__status=CourseEnrollment.Status.ACTIVE),
        ),
    ).order_by("code")

    return render(request, "courses/enrollment_management.html", {"page": page, "query": query})


@sensitive_post_parameters("join_key")
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def course_join_key(request, course_id):
    course = get_managed_course(request.user, course_id)
    require_active_course(course)
    initial = {"course_id": course.join_id, "capacity": course.capacity}
    form = CourseJoinKeyForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST":
        if request.POST.get("action") == "disable":
            enrollments.disable_join_key(request.user, course.pk)
            messages.success(request, "Self-enrollment is off. Current students keep their access.")
            return redirect("courses:course_join_key", course.pk)
        if form.is_valid():
            data = form.cleaned_data
            try:
                enrollments.configure_enrollment(
                    request.user, course.pk, data["course_id"], data["capacity"], data["join_key"],
                )
            except ValidationError as error:
                form.add_error(None, error)
            except IntegrityError:
                form.add_error("course_id", "This course ID is already in use.")
            else:
                if data["join_key"]:
                    messages.success(request, f'Join key saved. Share course ID {data["course_id"]} and the key with your students.')
                else:
                    messages.success(request, "Enrollment settings saved. The join key is unchanged.")
                return redirect("courses:course_join_key", course.pk)
    return render(request, "courses/course_join_key.html", {
        "course": course, "form": form, "enabled": CourseJoinKey.objects.filter(course=course).exists(),
        "active_count": course.enrollments.filter(status=CourseEnrollment.Status.ACTIVE).count(),
    })


@login_required
@require_http_methods(["GET", "POST"])
def manage_enrollments(request, course_id):
    course = get_managed_course(request.user, course_id)
    adding = request.GET.get("tab") == "add" or request.method == "POST"
    query = request.GET.get("q", "").strip()[:120]
    status = request.GET.get("status", "")
    roster = course.enrollments.all()
    active_count = roster.filter(status=CourseEnrollment.Status.ACTIVE).count()
    form = None
    if adding:
        require_active_course(course)
        form = EnrollmentForm(request.POST if request.method == "POST" else None)
        if form.is_valid():
            try:
                count = enrollments.enroll_students(
                    request.user, course.pk, [student.pk for student in form.cleaned_data["students"]],
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, f"Enrolled {count} student{'s' if count != 1 else ''} in {course.code}.")
                return redirect("courses:manage_enrollments", course.pk)
        candidates = enrollments.eligible_students().exclude(pk__in=roster.values("student_id"))
        rows = enrollments.search_students(candidates, query).order_by("username")
    else:
        if status in CourseEnrollment.Status.values:
            roster = roster.filter(status=status)
        rows = enrollments.search_students(roster, query, "student__").select_related(
            "student", "enrolled_by",
        ).order_by("student__username")
    page = Paginator(rows, 15).get_page(request.GET.get("page"))
    return render(request, "courses/enrollments.html", {
        "course": course, "active_count": active_count, "form": form, "page": page,
        "full": course.capacity is not None and active_count >= course.capacity,
        "query": query, "status": status, "statuses": CourseEnrollment.Status.choices,
    })


@login_required
@require_POST
def enrollment_status(request, course_id, enrollment_id):
    try:
        enrollment = enrollments.change_status(
            request.user, course_id, enrollment_id, request.POST.get("status"),
        )
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(
            request, f"Enrollment for {enrollment.student} is now {enrollment.get_status_display().lower()}.",
        )
    return redirect(reverse("courses:manage_enrollments", args=[course_id], query=request.GET))


@sensitive_post_parameters("join_key")
@never_cache
@student_required
@require_http_methods(["GET", "POST"])
def student_enrollment(request):
    form = JoinCourseForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        if retry_after("course-join", request.user.pk, 10, 300):
            form.add_error(None, "Too many join attempts. Try again in five minutes.")
        else:
            try:
                course, created = enrollments.join_course(
                    request.user, form.cleaned_data["course_id"], form.cleaned_data["join_key"],
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                if created:
                    messages.success(request, f"You joined {course}.")
                else:
                    messages.info(request, f"You are already enrolled in {course.code}.")
                return redirect("courses:student_enrollment")
    courses = enrollments.student_enrollments(request.user)
    return render(request, "courses/my_courses.html", {
        "join_form": form,
        "enrollment_tab": True,
        "page": Paginator(courses, STUDENT_COURSES_PER_PAGE).get_page(request.GET.get("page")),
    })


@never_cache
@student_required
@require_GET
def my_courses(request):
    courses = enrollments.student_enrollments(request.user).filter(
        status=CourseEnrollment.Status.ACTIVE, course__is_active=True,
    )
    return render(request, "courses/my_courses.html", {
        "page": Paginator(courses, STUDENT_COURSES_PER_PAGE).get_page(request.GET.get("page")),
    })


def student_lecture_catalogue(user, course_id):
    course = get_object_or_404(enrollments.available_courses(user), pk=course_id)
    return course, course.lectures.filter(is_verified=True).order_by("number")


@student_required
@require_GET
def student_lectures(request, course_id):
    course, lectures = student_lecture_catalogue(request.user, course_id)
    return render(request, "courses/student_lectures.html", {
        "course": course, "lectures": lectures.only("number", "title"),
    })


@student_required
@require_GET
def student_lecture(request, course_id, lecture_id):
    course, lectures = student_lecture_catalogue(request.user, course_id)
    lecture = get_object_or_404(lectures, pk=lecture_id)
    lecture_ids = lectures.values_list("pk", flat=True)
    return render(request, "courses/student_lecture.html", {
        "course": course,
        "lecture": lecture,
        "previous_id": lecture_ids.filter(number__lt=lecture.number).last(),
        "next_id": lecture_ids.filter(number__gt=lecture.number).first(),
    })


def handout_form_context(course):
    return {
        "course": course,
        "queued_uploads": settings.HANDOUT_QUEUE,
        "has_lectures": course.lectures.exists(),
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
        if job.unassigned:
            if page.paginator.count:
                job.proposals = review_proposals(course, job.proposals, job.unassigned)
                job.match_digest = proposal_digest(job.proposals)
            else:
                job.no_targets = True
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
        for change in job.proposals or []:
            if change.get("examples") and change["id"] in lectures:
                lecture = lectures[change["id"]]
                lecture.exam_drafts = getattr(lecture, "exam_drafts", [])
                lecture.exam_drafts.append({"document_id": job.document_id, "examples": change["examples"]})
        job.parents = sorted(
            (lectures[pk] for pk in job.parents if pk in lectures), key=lambda item: item.number,
        )


def prepare_lecture_content(course, page):
    """Keep approved source material available without repeating it in the lesson."""
    source_ids = set()
    for lecture in page:
        sources = lecture.current_sources
        lecture.has_merged_notes = bool(sources)
        included = set(sources.get("topics", []))
        lecture.merged_topics, lecture.visible_topics = [], []
        for topic in lecture.topics.all():
            if included and topic.content_digest in included:
                lecture.merged_topics.append(topic)
            else:
                lecture.visible_topics.append(topic)

        documents = set(sources.get("documents", []))
        lecture.merged_decks = []
        decks = lecture.slide_decks
        lecture.slide_decks = []
        for deck in decks:
            if deck.document.status == Document.Status.ARCHIVED:
                continue
            if deck.document_id in documents:
                lecture.merged_decks.append(deck)
                documents.remove(deck.document_id)
            else:
                lecture.slide_decks.append(deck)
        lecture.source_ids = documents
        source_ids.update(documents)

    materials = course.documents.exclude(status=Document.Status.ARCHIVED).in_bulk(source_ids)
    for lecture in page:
        lecture.source_materials = [materials[pk] for pk in sorted(lecture.source_ids) if pk in materials]
    prefetch_related_objects([deck for lecture in page for deck in lecture.slide_decks], "slides")


@login_required
@require_GET
def course_detail(request, course_id):

    course = get_managed_course(
        request.user,
        course_id,
    )

    decks = LecturePresentation.objects.filter(document__course=course).select_related(
        "document",
    ).order_by("created_at", "pk")
    lectures = Paginator(course.lectures.order_by("number").prefetch_related(
        Prefetch("topics", queryset=Topic.objects.order_by("lecture_id", "sequence", "pk")),
        Prefetch("presentations", queryset=decks, to_attr="slide_decks"),
    ), LECTURES_PER_PAGE).get_page(request.GET.get("page"))
    prepare_lecture_content(course, lectures)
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
                proposals=F("processing_report__proposals"),
                omitted=F("processing_report__omitted"),
                outline_plan=F("processing_report__outline_plan"),
                unassigned=F("processing_report__unassigned"),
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
    try:
        result = import_handout(course, request.user, request.FILES.get("handout"))
    except JobCancelled:
        messages.info(request, "Processing was cancelled.")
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
        if "existing" in result:
            document = result["existing"]
            if document.status == Document.Status.NEEDS_REVIEW and document.processing_version in GENERATION_VERSIONS:
                messages.info(request, "Opened the existing review for this PDF.")
                return redirect(reverse("courses:course_detail", args=[course.pk]) + f"#review-{document.pk}")
            if document.status == Document.Status.PROCESSING:
                messages.info(request, "This PDF is being processed. No new job was started.")
            else:
                messages.info(request, "Opened the saved PDF. No new copy was created.")
            return redirect("courses:document_detail", pk=document.pk)
        if result.get("proposals") or result.get("unassigned"):
            messages.success(request, "Proposed improvements are ready for review. No new lectures were created.")
            return redirect("courses:course_detail", course_id=course.pk)
        if "proposals" in result:
            messages.info(request, "The notes already cover this material. No changes made.")
            return redirect("courses:course_detail", course_id=course.pk)
        lectures, topics = len(result["lecture_ids"]), len(result["topic_ids"])
        messages.success(request, f"Ready for review: {lectures} lecture{'s' if lectures != 1 else ''} and {topics} topic{'s' if topics != 1 else ''}.")
    return redirect("courses:course_detail", course_id=course.pk)


@login_required
@require_POST
def create_outline_content(request, pk):
    return generate_material(request, pk, enrich=False)


@login_required
@require_POST
def enrich_lectures(request, pk):
    return generate_material(request, pk, enrich=True)


def generate_material(request, pk, *, enrich, upload_counted=False):
    documents = Document.objects.filter(course__in=managed_courses(request.user))
    outline = {"document_type": Document.DocumentType.OUTLINE}
    document = get_object_or_404(
        documents.exclude(**outline) if enrich else documents.filter(**outline), pk=pk,
    )
    require_active_course(document.course)
    back = reverse("courses:document_detail", args=[pk]) if enrich else reverse("courses:course_outlines", args=[document.course_id])
    if not upload_counted and retry_after("uploads" if enrich else "outline-generation", request.user.pk, settings.HANDOUTS_PER_DAY, 86400):
        messages.error(request, "Daily generation limit reached. Please try again tomorrow.")
        return redirect(back)
    try:
        job = start_material_job(pk, request.user, enrich=enrich, merge=request.POST.get("merge") == "yes")
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect(back)
    except (Document.DoesNotExist, IntegrityError):
        messages.error(request, "The material changed. Refresh the page before retrying.")
        return redirect(back)
    if job is None:
        messages.info(request, "This material is already being processed or has a saved result.")
        return redirect(back)
    if job.status == ProcessingJob.Status.PENDING:
        if document.document_type == Document.DocumentType.PAST_PAPER:
            messages.success(request, "Past paper queued. Refresh the course to review solved examples.")
            return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{pk}")
        messages.success(request, "Content generation queued. Refresh to check progress and review any additions.")
        return redirect(back)
    else:
        try:
            report = process_pdf_job(job)
        except JobCancelled:
            messages.info(request, "Processing was cancelled.")
            return redirect("courses:document_list")
        except Exception as error:
            exam_error = document.document_type == Document.DocumentType.PAST_PAPER and isinstance(error, ValidationError)
            fail(job, error.messages[0] if exam_error else None)
            if isinstance(error, ValidationError):
                messages.error(request, error.messages[0])
            elif isinstance(error, (OpenAIError, SchemaError, OSError, IntegrityError, Course.DoesNotExist)):
                messages.error(request, "Generation failed. Check the source file, API access and quota before retrying.")
            else:
                raise
            return redirect(back)
        if document.document_type == Document.DocumentType.PAST_PAPER:
            messages.success(request, "Solved examples are ready. Check the lecture matches and answers before approval.")
            return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{pk}")
        if report.get("outline_plan"):
            messages.success(request, "Review the full outline and the placement of your existing content.")
            return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{pk}")
        if report.get("proposals") or report.get("unassigned"):
            messages.success(request, "Review each revised lecture before replacing your notes.")
            return redirect(reverse("courses:course_detail", args=[document.course_id]) + f"#review-{pk}")
        lectures, topics = len(report["lecture_ids"]), len(report["topic_ids"])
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
    needs_confirmation = document.processing_version in (OUTLINE_VERSION, ENRICH_VERSION)
    if not job or (needs_confirmation and request.POST.get("job") != str(job.pk)):
        messages.error(request, "This review is out of date. Review the latest content before approving.")
        return redirect("courses:course_detail", course_id=course.pk)
    plan = job.processing_report.get("outline_plan")
    if (plan or document.processing_version == ENRICH_VERSION) and request.POST.get("discard") == "yes":
        document.status = Document.Status.UPLOADED
        document.processing_version = "pptx-v1" if document.document_type == Document.DocumentType.PPTX else ""
        document.save(update_fields=["status", "processing_version"])
        messages.success(request, "Suggestions discarded. Existing lectures are unchanged.")
        return redirect("courses:document_detail", pk=document.pk)
    if needs_confirmation and request.POST.get("reviewed") != "yes":
        messages.error(request, "Confirm that you reviewed the proposed additions before approving.")
        return redirect(reverse("courses:course_detail", args=[course.pk]) + f"#review-{document.pk}")
    report = job.processing_report
    if plan:
        try:
            ids = apply_plan(course, plan)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("courses:course_detail", course_id=course.pk)
        except (IntegrityError, ProtectedError):
            messages.error(request, "The outline could not be applied safely. Existing course content is unchanged.")
            return redirect("courses:course_detail", course_id=course.pk)
        job.processing_report = {**report, "affected_ids": ids}
        job.save(update_fields=["processing_report"])
    elif document.processing_version == ENRICH_VERSION:
        try:
            if report.get("merge_lecture") and not LecturePresentation.objects.filter(
                document=document, lecture_id=report["merge_lecture"],
            ).exists():
                raise ValidationError("The presentation moved. Discard this draft and merge it again.")
            proposals = review_proposals(course, report["proposals"], report.get("unassigned"))
            if report.get("unassigned") and proposal_digest(proposals) != request.POST.get("match_digest"):
                raise ValidationError("Lecture matches changed. Review the latest suggestions before approving.")
            apply_proposals(course, proposals, document.pk)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect(reverse("courses:course_detail", args=[course.pk]) + f"#review-{document.pk}")
        except IntegrityError:
            messages.error(request, "The lecture or topic changed. Review the course before retrying.")
            return redirect("courses:course_detail", course_id=course.pk)
        if report.get("unassigned"):
            job.processing_report = {**report, "proposals": proposals, "unassigned": []}
            job.save(update_fields=["processing_report"])
    else:
        lectures = course.lectures.select_for_update().filter(pk__in=report["lecture_ids"])
        topics = Topic.objects.select_for_update().filter(lecture__course=course)
        if "topic_ids" in report:
            topics = topics.filter(pk__in=report["topic_ids"])
        else:
            # Existing handout jobs recorded only the lectures they created.
            topics = topics.filter(lecture__in=lectures)
        try:
            for records in (lectures, topics):
                for fields in records.values_list("title", "description").iterator():
                    require_english(fields)
        except ValidationError:
            messages.error(request, "Edit the non-English lecture or topic text before approving.")
            return redirect("courses:course_detail", course_id=course.pk)
        lectures.update(is_verified=True)
        topics.update(is_verified=True)
    document.approved_by = request.user
    document.approved_at = timezone.now()
    document.status = Document.Status.READY
    document.save(update_fields=["approved_by", "approved_at", "status"])
    if report.get("proposals") and report["proposals"][0].get("examples"):
        messages.success(request, "Solved examples added to the matched lectures.")
        first = course.lectures.get(pk=report["proposals"][0]["id"])
        return redirect(lecture_location(course, first).split("#")[0] + f"#lecture-{first.pk}")
    if document.processing_version == ENRICH_VERSION:
        messages.success(request, "Lecture improvements approved.")
    else:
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
            except ValidationError:
                form.add_error(None, "Correct non-English lecture or topic text before copying this course.")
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
@require_http_methods(["GET", "POST"])
def course_delete(request, course_id):
    if request.method != "POST" or request.POST.get("confirm") != "delete":
        course = get_managed_course(request.user, course_id)
        return render(request, "courses/course_delete.html", {
            "course": course,
            "lecture_count": course.lectures.count(),
            "material_count": course.documents.count(),
            "cancel_url": reverse("courses:course_list"),
        })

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
            "Another record still references this course. No data was deleted."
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
