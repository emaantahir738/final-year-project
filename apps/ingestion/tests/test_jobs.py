import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.courses.models import Course, Document
from apps.ingestion.models import Job
from apps.ingestion.services.jobs import (
    claim_next_job,
    complete_extraction,
    enqueue_handout_extraction,
    fail_claimed_job,
    recover_stale_jobs,
    retry_failed_extraction,
)
from apps.ingestion.worker import WorkerLock


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class JobTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.override = override_settings(
            DATA_DIR=Path(self.temp.name),
            PRIVATE_DOCUMENT_ROOT=Path(self.temp.name) / "uploads",
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.teacher = get_user_model().objects.create_user(username="teacher", password="SafePass123!")
        UserProfile.objects.create(user=self.teacher, role=UserProfile.Role.TEACHER)
        self.course = Course.objects.create(code="JOB101", title="Jobs")
        self.document = Document.objects.create(
            course=self.course,
            kind=Document.Kind.HANDOUT,
            file="handouts/source.pdf",
            original_name="source.pdf",
            sha256="a" * 64,
            size_bytes=100,
            page_count=1,
            uploaded_by=self.teacher,
        )

    def test_enqueue_is_idempotent_for_active_document(self):
        first = enqueue_handout_extraction(self.teacher, self.document.pk)
        second = enqueue_handout_extraction(self.teacher, self.document.pk)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Job.objects.count(), 1)

    def test_transient_failures_retry_and_terminal_failure_is_persisted(self):
        enqueue_handout_extraction(self.teacher, self.document.pk)
        for expected_attempt in (1, 2, 3):
            Job.objects.update(available_at=timezone.now())
            claimed = claim_next_job()
            self.assertEqual(claimed.attempts, expected_attempt)
            fail_claimed_job(
                claimed,
                expected_attempt,
                "TEMPORARY_STORAGE_ERROR",
                "A temporary storage error interrupted processing.",
                transient=True,
            )
        claimed.refresh_from_db()
        self.document.refresh_from_db()
        self.assertEqual(claimed.status, Job.Status.FAILED)
        self.assertEqual(claimed.attempts, 3)
        self.assertEqual(self.document.status, Document.Status.FAILED)
        self.assertNotIn("Traceback", claimed.safe_error)

    def test_stale_running_job_is_requeued(self):
        job = enqueue_handout_extraction(self.teacher, self.document.pk)
        job.status = Job.Status.RUNNING
        job.attempts = 1
        job.heartbeat_at = timezone.now() - timedelta(hours=1)
        job.save(update_fields=("status", "attempts", "heartbeat_at"))
        self.assertEqual(recover_stale_jobs(), 1)
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.QUEUED)

    def test_terminal_failure_can_be_retried_as_a_new_logical_job(self):
        queued = enqueue_handout_extraction(self.teacher, self.document.pk)
        claimed = claim_next_job()
        fail_claimed_job(claimed, claimed.attempts, "DOCUMENT_INVALID", "Invalid PDF.")
        queued.refresh_from_db()
        retry = retry_failed_extraction(self.teacher, self.document.pk)
        self.assertNotEqual(queued.pk, retry.pk)
        self.assertEqual(retry.status, Job.Status.QUEUED)

    def test_exclusive_worker_lock_can_be_reacquired_after_release(self):
        first = WorkerLock()
        second = WorkerLock()
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_old_attempt_cannot_publish_results(self):
        enqueue_handout_extraction(self.teacher, self.document.pk)
        claimed = claim_next_job()
        self.assertFalse(complete_extraction(claimed.pk, claimed.attempts - 1, {}))
        self.assertFalse(self.document.segments.exists())

    def test_retired_document_cannot_publish_extraction_results(self):
        enqueue_handout_extraction(self.teacher, self.document.pk)
        claimed = claim_next_job()
        self.document.status = Document.Status.RETIRED
        self.document.save(update_fields=("status",))
        self.assertFalse(complete_extraction(claimed.pk, claimed.attempts, {}))
        self.document.refresh_from_db()
        claimed.refresh_from_db()
        self.assertEqual(self.document.status, Document.Status.RETIRED)
        self.assertEqual(claimed.status, Job.Status.FAILED)
        self.assertFalse(self.document.segments.exists())

    def test_one_shot_worker_processes_at_most_one_queued_job(self):
        second_document = Document.objects.create(
            course=self.course,
            kind=Document.Kind.HANDOUT,
            file="handouts/second.pdf",
            original_name="second.pdf",
            sha256="b" * 64,
            size_bytes=100,
            page_count=1,
            uploaded_by=self.teacher,
        )
        first_job = enqueue_handout_extraction(self.teacher, self.document.pk)
        second_job = enqueue_handout_extraction(self.teacher, second_document.pk)
        call_command("run_worker", once=True, stdout=StringIO())
        first_job.refresh_from_db()
        second_job.refresh_from_db()
        self.assertEqual(first_job.attempts + second_job.attempts, 1)
