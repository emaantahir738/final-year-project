import logging
import sqlite3
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.courses.models import Document

from ..models import Job

logger = logging.getLogger(__name__)
RETRY_DELAYS = (5, 30)


def _require_teacher(actor):
    profile = getattr(actor, "profile", None)
    if not getattr(actor, "is_authenticated", False) or not profile or profile.role != UserProfile.Role.TEACHER:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied


@transaction.atomic
def enqueue_handout_extraction(actor, document_id):
    _require_teacher(actor)
    document = Document.objects.select_for_update().get(pk=document_id)
    if document.kind != Document.Kind.HANDOUT:
        raise ValidationError("Only course handouts can be extracted.")
    if document.status == Document.Status.RETIRED:
        raise ValidationError("Retired documents cannot be processed.")
    active_job = Job.objects.filter(
        kind=Job.Kind.EXTRACT_HANDOUT,
        payload__document_id=document.pk,
        status__in=(Job.Status.QUEUED, Job.Status.RUNNING),
    ).first()
    if active_job:
        return active_job
    if document.status not in (Document.Status.UPLOADED, Document.Status.FAILED):
        raise ValidationError("This document is already processed or under review.")
    key = f"extract:{document.pk}:{uuid.uuid4().hex}"
    job = Job.objects.create(
        kind=Job.Kind.EXTRACT_HANDOUT,
        status=Job.Status.QUEUED,
        payload={"document_id": document.pk},
        idempotency_key=key,
        requested_by=actor,
    )
    document.status = Document.Status.PROCESSING
    document.save(update_fields=("status", "updated_at"))
    logger.info("Extraction job queued", extra={"job_id": job.pk, "document_id": document.pk})
    return job


@transaction.atomic
def retry_failed_extraction(actor, document_id):
    _require_teacher(actor)
    document = Document.objects.get(pk=document_id)
    if document.status != Document.Status.FAILED:
        raise ValidationError("Only failed documents may be retried.")
    return enqueue_handout_extraction(actor, document_id)


def recover_stale_jobs():
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.JOB_STALE_SECONDS)
    recovered = 0
    stale_jobs = Job.objects.filter(
        status=Job.Status.RUNNING, heartbeat_at__lt=cutoff
    ).order_by("created_at")
    for job in stale_jobs.iterator():
        with transaction.atomic():
            current = Job.objects.select_for_update().get(pk=job.pk)
            if current.status != Job.Status.RUNNING or current.heartbeat_at and current.heartbeat_at >= cutoff:
                continue
            document_id = current.payload.get("document_id")
            document = Document.objects.filter(pk=document_id).first()
            if not document or document.status == Document.Status.RETIRED:
                current.status = Job.Status.FAILED
                current.error_code = "SOURCE_UNAVAILABLE"
                current.safe_error = "The source document is unavailable or retired."
                current.finished_at = now
                current.save()
                continue
            if current.attempts >= settings.JOB_MAX_ATTEMPTS:
                current.status = Job.Status.FAILED
                current.error_code = "RETRY_LIMIT_REACHED"
                current.safe_error = "Processing stopped after the retry limit was reached."
                current.finished_at = now
                document.status = Document.Status.FAILED
                document.save(update_fields=("status", "updated_at"))
            else:
                current.status = Job.Status.QUEUED
                current.available_at = now
                current.heartbeat_at = None
                current.started_at = None
                current.error_code = "INTERRUPTED"
                current.safe_error = "An interrupted processing attempt was safely requeued."
                current.save()
            recovered += 1
    if recovered:
        logger.warning("Recovered stale extraction jobs", extra={"count": recovered})
    return recovered


def claim_next_job():
    now = timezone.now()
    job = Job.objects.filter(
        status=Job.Status.QUEUED,
        available_at__lte=now,
        kind=Job.Kind.EXTRACT_HANDOUT,
    ).order_by("created_at").first()
    if not job:
        return None
    with transaction.atomic():
        claimed = Job.objects.filter(pk=job.pk, status=Job.Status.QUEUED, available_at__lte=now).update(
            status=Job.Status.RUNNING,
            attempts=F("attempts") + 1,
            started_at=now,
            heartbeat_at=now,
            finished_at=None,
            error_code="",
            safe_error="",
            updated_at=now,
        )
        if not claimed:
            return None
        job.refresh_from_db()
        document_id = job.payload.get("document_id")
        updated = Document.objects.filter(
            pk=document_id,
            status__in=(Document.Status.UPLOADED, Document.Status.FAILED, Document.Status.PROCESSING),
        ).update(status=Document.Status.PROCESSING, updated_at=now)
        if not updated:
            job.status = Job.Status.FAILED
            job.error_code = "SOURCE_UNAVAILABLE"
            job.safe_error = "The source document is unavailable or retired."
            job.finished_at = now
            job.save()
            return None
    logger.info("Extraction job started", extra={"job_id": job.pk, "attempt": job.attempts})
    return job


def heartbeat(job_id, attempt, progress=None):
    updates = {"heartbeat_at": timezone.now(), "updated_at": timezone.now()}
    if progress is not None:
        updates["result"] = {"progress": progress}
    Job.objects.filter(pk=job_id, status=Job.Status.RUNNING, attempts=attempt).update(**updates)


@transaction.atomic
def complete_extraction(job_id, attempt, result):
    job = Job.objects.select_for_update().filter(
        pk=job_id, status=Job.Status.RUNNING, attempts=attempt
    ).first()
    if not job:
        return False
    document_id = job.payload.get("document_id")
    document = Document.objects.select_for_update().filter(pk=document_id).first()
    if not document or document.status == Document.Status.RETIRED:
        job.status = Job.Status.FAILED
        job.error_code = "SOURCE_UNAVAILABLE"
        job.safe_error = "The source document is unavailable or retired."
        job.finished_at = timezone.now()
        job.save()
        return False
    if document.status != Document.Status.PROCESSING:
        raise ValidationError("The document is no longer in a processable state.")
    _validate_extraction_result(document, result)
    from apps.courses.models import PageSegment

    PageSegment.objects.filter(document=document).delete()
    PageSegment.objects.bulk_create([
        PageSegment(
            document=document,
            page_number=segment["page_number"],
            segment_number=segment["segment_number"],
            text=segment["text"],
            lecture_id=segment.get("lecture_id"),
            topic_id=segment.get("topic_id"),
            warnings=segment.get("warnings", []),
        )
        for segment in result["segments"]
    ])
    document.page_count = result["page_count"]
    document.status = Document.Status.NEEDS_REVIEW
    document.save(update_fields=("page_count", "status", "updated_at"))
    job.status = Job.Status.SUCCEEDED
    job.result = {"page_count": result["page_count"], "segment_count": len(result["segments"])}
    job.error_code = ""
    job.safe_error = ""
    job.finished_at = timezone.now()
    job.heartbeat_at = job.finished_at
    job.save()
    logger.info("Extraction job completed", extra={"job_id": job.pk, "document_id": document.pk})
    return True


def _validate_extraction_result(document, result):
    from apps.courses.models import Lecture, Topic

    if not isinstance(result, dict) or result.get("document_id") != document.pk:
        raise ValidationError("Extraction results do not match the requested document.")
    page_count = result.get("page_count")
    segments = result.get("segments")
    if (
        not isinstance(page_count, int)
        or isinstance(page_count, bool)
        or page_count != document.page_count
        or not isinstance(segments, list)
        or not segments
    ):
        raise ValidationError("Extraction results do not account for the document pages.")
    by_page = {}
    lecture_ids = set(Lecture.objects.filter(course=document.course).values_list("pk", flat=True))
    topic_ids = dict(Topic.objects.filter(lecture__course=document.course).values_list("pk", "lecture_id"))
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValidationError("Extraction produced an invalid page segment.")
        page = segment.get("page_number")
        number = segment.get("segment_number")
        text = segment.get("text")
        lecture_id = segment.get("lecture_id")
        topic_id = segment.get("topic_id")
        warnings = segment.get("warnings", [])
        if (
            not isinstance(page, int) or isinstance(page, bool) or page < 1 or page > page_count
            or not isinstance(number, int) or isinstance(number, bool) or number < 1
            or not isinstance(text, str)
            or not isinstance(warnings, list)
            or any(not isinstance(warning, str) for warning in warnings)
        ):
            raise ValidationError("Extraction produced invalid page or segment metadata.")
        if lecture_id is not None and lecture_id not in lecture_ids:
            raise ValidationError("Extraction suggested a lecture outside the document course.")
        if topic_id is not None and (not lecture_id or topic_ids.get(topic_id) != lecture_id):
            raise ValidationError("Extraction suggested a topic outside the selected lecture.")
        by_page.setdefault(page, set()).add(number)
    if set(by_page) != set(range(1, page_count + 1)):
        raise ValidationError("Extraction results omit one or more physical PDF pages.")
    for numbers in by_page.values():
        if numbers != set(range(1, len(numbers) + 1)):
            raise ValidationError("Extraction segment numbers are not sequential within a page.")


@transaction.atomic
def fail_claimed_job(job, attempt, code, message, transient=False):
    current = Job.objects.select_for_update().filter(
        pk=job.pk, status=Job.Status.RUNNING, attempts=attempt
    ).first()
    if not current:
        return
    document = Document.objects.filter(pk=current.payload.get("document_id")).first()
    now = timezone.now()
    if transient and current.attempts < settings.JOB_MAX_ATTEMPTS and document and document.status != Document.Status.RETIRED:
        delay = RETRY_DELAYS[min(current.attempts - 1, len(RETRY_DELAYS) - 1)]
        current.status = Job.Status.QUEUED
        current.available_at = now + timedelta(seconds=delay)
        current.heartbeat_at = None
        current.error_code = code
        current.safe_error = message
        current.save()
        logger.warning("Extraction job retry scheduled", extra={"job_id": current.pk, "attempt": current.attempts})
        return
    current.status = Job.Status.FAILED
    current.error_code = code
    current.safe_error = message
    current.finished_at = now
    current.save()
    if document and document.status != Document.Status.RETIRED:
        document.status = Document.Status.FAILED
        document.save(update_fields=("status", "updated_at"))
    logger.error("Extraction job failed", extra={"job_id": current.pk, "error_code": code})


def process_job(job):
    from .handlers import HANDLERS

    attempt = job.attempts
    try:
        handler = HANDLERS.get(job.kind)
        if not handler:
            fail_claimed_job(job, attempt, "UNSUPPORTED_JOB", "This processing job type is not supported.")
            return
        result = handler(job.payload["document_id"], lambda progress: heartbeat(job.pk, attempt, progress))
        complete_extraction(job.pk, attempt, result)
    except FileNotFoundError:
        fail_claimed_job(job, attempt, "SOURCE_UNAVAILABLE", "The private source document is unavailable.")
    except OSError:
        fail_claimed_job(job, attempt, "TEMPORARY_STORAGE_ERROR", "A temporary storage error interrupted processing.", transient=True)
    except OperationalError as exc:
        cause = exc.__cause__
        sqlite_code = getattr(cause, "sqlite_errorcode", None)
        transient = bool(
            sqlite_code
            and (sqlite_code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        )
        if not transient:
            transient = "database is locked" in str(exc).casefold() or "database table is locked" in str(exc).casefold()
        if transient:
            fail_claimed_job(
                job, attempt, "SQLITE_BUSY", "The local database is temporarily busy.", transient=True
            )
        else:
            fail_claimed_job(job, attempt, "DATABASE_ERROR", "Processing could not access the local database.")
    except ValidationError:
        fail_claimed_job(job, attempt, "DOCUMENT_INVALID", "The document could not be processed. Check that it is a valid, unencrypted handout PDF.")
    except IntegrityError:
        fail_claimed_job(job, attempt, "RESULT_INTEGRITY_ERROR", "Extracted content could not be stored consistently.")
    except TimeoutError:
        fail_claimed_job(job, attempt, "TEMPORARY_PROCESSING_ERROR", "A temporary processing error occurred.", transient=True)
    except Exception:
        logger.exception("Unexpected extraction failure", extra={"job_id": job.pk})
        fail_claimed_job(job, attempt, "PROCESSING_ERROR", "Processing failed unexpectedly. Please contact an administrator.")
