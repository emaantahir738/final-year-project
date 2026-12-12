import logging
from datetime import timedelta
from time import sleep
from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from apps.courses.models import Document
from apps.courses.permissions import managed_courses, require_active_course
from apps.ingestion.models import ProcessingJob
from apps.ingestion.services.handouts import (
    HANDOUT_VERSION, UnreadableHandout, generate_outline, read_pages, save_outline,
)

logger = logging.getLogger(__name__)


@transaction.atomic
def claim():
    jobs = ProcessingJob.objects.filter(document__processing_version=HANDOUT_VERSION).select_for_update(
        skip_locked=connection.features.has_select_for_update_skip_locked
    )
    cutoff = timezone.now() - timedelta(hours=1)
    for stale in jobs.filter(status="running", started_at__lt=cutoff):
        fail(stale)
    job = jobs.filter(status="pending").first()
    if job:
        job.status = ProcessingJob.Status.RUNNING
        job.current_stage = ProcessingJob.Stage.EXTRACTING
        job.worker_token = uuid4().hex
        job.attempts += 1
        job.started_at = timezone.now()
        job.save()
        Document.objects.filter(pk=job.document_id).update(status=Document.Status.PROCESSING)
    return job


@transaction.atomic
def fail(job, message="Generation failed. Check the PDF and upload it again to retry."):
    changed = ProcessingJob.objects.filter(pk=job.pk, status="running", worker_token=job.worker_token).update(
        status=ProcessingJob.Status.FAILED, completed_at=timezone.now(), error_message=message,
    )
    if changed:
        Document.objects.filter(pk=job.document_id).update(
            status=Document.Status.FAILED, error_message=message,
        )


class Command(BaseCommand):
    help = "Process queued PDF handouts. Use --once for a single job."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if not settings.OPENAI_API_KEY:
            raise CommandError("Configure OPENAI_API_KEY before starting the worker.")
        while True:
            close_old_connections()
            job = claim()
            if job:
                try:
                    document = job.document
                    course = managed_courses(document.uploaded_by).get(pk=document.course_id)
                    require_active_course(course)
                    with document.file.open("rb") as upload:
                        text, skipped = read_pages(upload)
                    save_outline(job, generate_outline(text), skipped)
                except UnreadableHandout as error:
                    fail(job, error.messages[0])
                except Exception as error:
                    logger.error("Handout job %s failed (%s)", job.pk, type(error).__name__)
                    fail(job)
            if options["once"]:
                return
            if not job:
                sleep(3)
