import logging
from datetime import timedelta
from time import monotonic, sleep
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.courses.models import Document
from apps.ingestion.models import ProcessingJob
from apps.ingestion.services.handouts import (
    GENERATION_VERSIONS, JobCancelled, UnreadableHandout, fail, process_pdf_job,
)

logger = logging.getLogger(__name__)


def available_jobs():
    return ProcessingJob.objects.filter(
        document__processing_version__in=GENERATION_VERSIONS,
    ).select_related("document").select_for_update(
        skip_locked=connection.features.has_select_for_update_skip_locked
    )


@transaction.atomic
def recover_stale_jobs():
    cutoff = timezone.now() - timedelta(hours=1)
    expired = Q(heartbeat_at__lt=cutoff) | Q(heartbeat_at__isnull=True, started_at__lt=cutoff)
    # Bound recovery work independently of the pending queue.
    for stale in available_jobs().filter(expired, status="running").order_by("heartbeat_at", "pk")[:25]:
        fail(stale)


@transaction.atomic
def claim():
    job = available_jobs().filter(status="pending").order_by("created_at", "pk").first()
    if job:
        job.status = ProcessingJob.Status.RUNNING
        job.current_stage = ProcessingJob.Stage.EXTRACTING
        job.worker_token = uuid4().hex
        job.attempts += 1
        job.started_at = timezone.now()
        job.heartbeat_at = job.started_at
        job.save(update_fields=["status", "current_stage", "worker_token", "attempts", "started_at", "heartbeat_at"])
        Document.objects.filter(pk=job.document_id).update(status=Document.Status.PROCESSING)
    return job


class Command(BaseCommand):
    help = "Process queued handouts and outline PDFs. Use --once for a single job."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if not settings.OPENAI_API_KEY:
            raise CommandError("Configure OPENAI_API_KEY before starting the worker.")
        next_recovery = 0
        while True:
            close_old_connections()
            if monotonic() >= next_recovery:
                recover_stale_jobs()
                next_recovery = monotonic() + 60
            job = claim()
            if job:
                try:
                    process_pdf_job(job)
                except JobCancelled:
                    logger.info("Handout job %s cancelled", job.pk)
                except UnreadableHandout as error:
                    fail(job, error.messages[0])
                except ValidationError as error:
                    fail(job, error.messages[0] if job.document.document_type == Document.DocumentType.PAST_PAPER else None)
                except Exception as error:
                    logger.error("Handout job %s failed (%s)", job.pk, type(error).__name__)
                    fail(job)
            if options["once"]:
                return
            if not job:
                sleep(3)
