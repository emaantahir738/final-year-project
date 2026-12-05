import hashlib
import logging
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4

import fitz
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.db.models.functions import Trim
from django.utils import timezone

from apps.accounts.models import UserProfile

from .forms import parse_catalogue_csv
from .models import Course, Document, Lecture, PageSegment, Topic

logger = logging.getLogger(__name__)


def require_teacher(actor):
    if not getattr(actor, "is_authenticated", False):
        raise PermissionDenied
    profile = getattr(actor, "profile", None)
    if not profile or profile.role != UserProfile.Role.TEACHER:
        raise PermissionDenied


@transaction.atomic
def set_course_active(course_id, active):
    course = Course.objects.get(pk=course_id)
    if active:
        Course.objects.exclude(pk=course.pk).filter(active=True).update(active=False)
    course.active = active
    course.save(update_fields=("active", "updated_at"))
    logger.info("Course activation changed", extra={"course_id": course.pk, "active": active})
    return course


@transaction.atomic
def import_catalogue(uploaded_file, course, actor):
    require_teacher(actor)
    lecture_data, topic_data = parse_catalogue_csv(uploaded_file, course)
    lectures = {}
    for number, title in lecture_data.items():
        lecture, _ = Lecture.objects.get_or_create(course=course, number=number, defaults={"title": title})
        lectures[number] = lecture
    for number, slug in topic_data:
        name, keywords = topic_data[(number, slug)]
        Topic.objects.get_or_create(
            lecture=lectures[number],
            slug=slug,
            defaults={"name": name, "keywords": keywords},
        )
    logger.info(
        "Catalogue imported",
        extra={"course_id": course.pk, "lecture_count": len(lecture_data), "topic_count": len(topic_data)},
    )
    return len(lecture_data), len(topic_data)


def _safe_original_name(name):
    base = os.path.basename(name.replace("\\", "/"))
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return (cleaned or "document.pdf")[:255]


def upload_document(uploaded_file, course, kind, actor):
    require_teacher(actor)
    if kind not in Document.Kind.values:
        raise ValidationError("Choose a supported document type.")
    if not course.pk or not Course.objects.filter(pk=course.pk).exists():
        raise ValidationError("Choose an existing course.")
    if not uploaded_file.name.lower().endswith(".pdf"):
        raise ValidationError("Only PDF files are accepted.")
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    if uploaded_file.size <= 0 or uploaded_file.size > limit:
        raise ValidationError(f"PDF must be between 1 byte and {settings.MAX_UPLOAD_MB} MB.")
    temp_dir = settings.DATA_DIR / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_name = None
    stored_name = None
    digest = hashlib.sha256()
    size = 0
    try:
        with tempfile.NamedTemporaryFile(dir=temp_dir, suffix=".pdf", delete=False) as temp:
            temp_name = temp.name
            for chunk in uploaded_file.chunks():
                size += len(chunk)
                if size > limit:
                    raise ValidationError(f"PDF exceeds the {settings.MAX_UPLOAD_MB} MB upload limit.")
                digest.update(chunk)
                temp.write(chunk)
        with open(temp_name, "rb") as source:
            if source.read(5) != b"%PDF-":
                raise ValidationError("The uploaded file does not have a valid PDF signature.")
        try:
            pdf = fitz.open(temp_name)
        except (fitz.FileDataError, RuntimeError, ValueError) as exc:
            raise ValidationError("The PDF is malformed or cannot be opened.") from exc
        with pdf:
            if pdf.is_encrypted:
                raise ValidationError("Password-protected PDFs are not supported.")
            page_count = pdf.page_count
        if page_count > settings.MAX_PDF_PAGES:
            raise ValidationError(f"PDF exceeds the {settings.MAX_PDF_PAGES}-page limit.")
        if page_count < 1:
            raise ValidationError("PDF must contain at least one page.")
        file_digest = digest.hexdigest()
        if Document.objects.filter(course=course, kind=kind, sha256=file_digest).exists():
            logger.warning("Duplicate document rejected", extra={"course_id": course.pk, "kind": kind})
            raise ValidationError("An identical document has already been uploaded for this course and type.")
        from .storage import PrivateDocumentStorage

        storage = PrivateDocumentStorage()
        folder = "handouts" if kind == Document.Kind.HANDOUT else "past_papers"
        desired = f"{folder}/{uuid4()}.pdf"
        with open(temp_name, "rb") as source:
            stored_name = storage.save(desired, source)
        try:
            with transaction.atomic():
                document = Document.objects.create(
                    course=course,
                    kind=kind,
                    file=stored_name,
                    original_name=_safe_original_name(uploaded_file.name),
                    sha256=file_digest,
                    size_bytes=size,
                    page_count=page_count,
                    uploaded_by=actor,
                    status=Document.Status.UPLOADED,
                )
        except IntegrityError as exc:
            storage.delete(stored_name)
            stored_name = None
            raise ValidationError("An identical document has already been uploaded for this course and type.") from exc
        logger.info("Document uploaded", extra={"document_id": document.pk, "course_id": course.pk, "kind": kind})
        return document
    except Exception:
        if stored_name:
            from .storage import PrivateDocumentStorage
            PrivateDocumentStorage().delete(stored_name)
        raise
    finally:
        if temp_name and Path(temp_name).exists():
            Path(temp_name).unlink()


@transaction.atomic
def save_segment_review(segment, *, text, lecture, topic):
    segment = PageSegment.objects.select_related("document").get(pk=segment.pk)
    if segment.document.status not in (Document.Status.NEEDS_REVIEW, Document.Status.READY):
        raise ValidationError("This document is not available for content review.")
    if lecture and lecture.course_id != segment.document.course_id:
        raise ValidationError("The selected lecture must belong to the document course.")
    if topic and (not lecture or topic.lecture_id != lecture.pk):
        raise ValidationError("The selected topic must belong to the selected lecture.")
    changed = (segment.text, segment.lecture_id, segment.topic_id) != (text, getattr(lecture, "pk", None), getattr(topic, "pk", None))
    segment.text = text
    segment.lecture = lecture
    segment.topic = topic
    if changed:
        segment.verified_by = None
        segment.verified_at = None
        if segment.document.status == Document.Status.READY:
            segment.document.status = Document.Status.NEEDS_REVIEW
            segment.document.save(update_fields=("status", "updated_at"))
    segment.full_clean()
    segment.save()
    return segment


@transaction.atomic
def verify_segment(segment_id, actor):
    require_teacher(actor)
    segment = PageSegment.objects.select_related("document", "lecture", "topic").get(pk=segment_id)
    if segment.document.status not in (Document.Status.NEEDS_REVIEW, Document.Status.READY):
        raise ValidationError("This document cannot be reviewed in its current state.")
    if segment.excluded:
        raise ValidationError("Restore the segment before verifying it.")
    if not segment.text.strip() or not segment.lecture_id or not segment.topic_id:
        raise ValidationError("Add text, lecture, and topic metadata before verification.")
    segment.full_clean()
    segment.verified_by = actor
    segment.verified_at = timezone.now()
    segment.save(update_fields=("verified_by", "verified_at", "updated_at"))
    logger.info("Segment verified", extra={"segment_id": segment.pk, "document_id": segment.document_id})
    return segment


@transaction.atomic
def exclude_segment(segment_id, actor, reason):
    require_teacher(actor)
    reason = reason.strip()
    if not reason:
        raise ValidationError("Provide a reason for excluding this segment.")
    segment = PageSegment.objects.select_related("document").get(pk=segment_id)
    if segment.document.status not in (Document.Status.NEEDS_REVIEW, Document.Status.READY):
        raise ValidationError("This document cannot be modified in its current state.")
    segment.excluded = True
    segment.exclusion_reason = reason
    segment.verified_by = None
    segment.verified_at = None
    segment.save(update_fields=("excluded", "exclusion_reason", "verified_by", "verified_at", "updated_at"))
    logger.info("Segment excluded", extra={"segment_id": segment.pk, "document_id": segment.document_id})
    if segment.document.status == Document.Status.READY:
        segment.document.status = Document.Status.NEEDS_REVIEW
        segment.document.save(update_fields=("status", "updated_at"))
    return segment


@transaction.atomic
def restore_segment(segment_id, actor):
    require_teacher(actor)
    segment = PageSegment.objects.select_related("document").get(pk=segment_id)
    if segment.document.status not in (Document.Status.NEEDS_REVIEW, Document.Status.READY):
        raise ValidationError("This document cannot be modified in its current state.")
    segment.excluded = False
    segment.exclusion_reason = ""
    segment.save(update_fields=("excluded", "exclusion_reason", "updated_at"))
    if segment.document.status == Document.Status.READY:
        segment.document.status = Document.Status.NEEDS_REVIEW
        segment.document.save(update_fields=("status", "updated_at"))
    logger.info("Segment restored for review", extra={"segment_id": segment.pk, "document_id": segment.document_id})
    return segment


@transaction.atomic
def approve_document(document_id, actor):
    require_teacher(actor)
    document = Document.objects.get(pk=document_id)
    if document.status not in (Document.Status.NEEDS_REVIEW, Document.Status.READY):
        raise ValidationError("This document cannot be approved in its current state.")
    segments = document.segments.all()
    if segments.count() == 0:
        raise ValidationError("A document needs extracted pages before approval.")
    pages = set(segments.values_list("page_number", flat=True))
    if not all(page in pages for page in range(1, document.page_count + 1)):
        raise ValidationError("Every physical PDF page must be accounted for before approval.")
    included = list(segments.filter(excluded=False).values_list(
        "text",
        "verified_at",
        "lecture_id",
        "topic_id",
        "lecture__course_id",
        "topic__lecture_id",
    ))
    if any(not text.strip() for text, *_ in included):
        raise ValidationError("Included segments must contain text.")
    if any(verified_at is None for _, verified_at, *_ in included):
        raise ValidationError("Verify or exclude every segment before approval.")
    if any(
        not lecture_id
        or not topic_id
        or lecture_course_id != document.course_id
        or topic_lecture_id != lecture_id
        for _, _, lecture_id, topic_id, lecture_course_id, topic_lecture_id in included
    ):
        raise ValidationError("Every included segment needs valid lecture and topic metadata.")
    if not any(text.strip() and verified_at and lecture_id and topic_id for text, verified_at, lecture_id, topic_id, _, _ in included):
        raise ValidationError("At least one usable verified segment is required.")
    document.status = Document.Status.READY
    document.save(update_fields=("status", "updated_at"))
    logger.info("Document approved", extra={"document_id": document.pk, "actor_id": actor.pk})
    return document


@transaction.atomic
def retire_document(document_id, actor):
    require_teacher(actor)
    document = Document.objects.get(pk=document_id)
    document.status = Document.Status.RETIRED
    document.save(update_fields=("status", "updated_at"))
    logger.info("Document retired", extra={"document_id": document.pk, "actor_id": actor.pk})
    return document


def eligible_segments(course=None, lecture_start=None, lecture_end=None, topic=None):
    queryset = PageSegment.objects.filter(
        document__kind=Document.Kind.HANDOUT,
        document__status=Document.Status.READY,
        document__course__active=True,
        verified_at__isnull=False,
        excluded=False,
        lecture__isnull=False,
        topic__isnull=False,
        lecture__course_id=F("document__course_id"),
        topic__lecture_id=F("lecture_id"),
    ).annotate(nonempty_text=Trim("text")).exclude(nonempty_text="").select_related(
        "document__course", "lecture", "topic"
    )
    if course is not None:
        queryset = queryset.filter(document__course=course)
    if lecture_start is not None:
        queryset = queryset.filter(lecture__number__gte=lecture_start)
    if lecture_end is not None:
        queryset = queryset.filter(lecture__number__lte=lecture_end)
    if topic is not None:
        queryset = queryset.filter(topic=topic)
    return queryset.order_by("document_id", "page_number", "segment_number")
