from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from .management.commands.process_handouts import claim, recover_stale_jobs
from .models import ProcessingJob
from .services.handouts import HANDOUT_VERSION, heartbeat


def enqueue(course, index):
    document = course.documents.create(
        uploaded_by=course.created_by, original_filename="notes.pdf", file="notes.pdf",
        file_size=100, total_pages=1, file_hash=f"{index:064x}", processing_version=HANDOUT_VERSION,
    )
    return document.processing_jobs.create()


class WorkerRecoveryTests(AccountTestCase):
    def test_only_abandoned_jobs_expire(self):
        teacher = make_account("worker", Role.TEACHER)
        course = Course.objects.create(code="CS", title="Computing", created_by=teacher)
        for index in range(3):
            enqueue(course, index)
        active, stale, legacy = claim(), claim(), claim()
        self.assertIsNone(claim())
        old = timezone.now() - timedelta(hours=2)
        ProcessingJob.objects.update(started_at=old, heartbeat_at=old)
        ProcessingJob.objects.filter(pk=legacy.pk).update(heartbeat_at=None)
        heartbeat(active, ProcessingJob.Stage.LLM_ASSISTANCE, force=True)
        recover_stale_jobs()
        active.refresh_from_db()
        self.assertEqual(active.status, ProcessingJob.Status.RUNNING)
        for item in (stale, legacy):
            item.refresh_from_db()
            self.assertEqual(item.status, ProcessingJob.Status.FAILED)
            self.assertEqual(item.document.status, Document.Status.FAILED)
            with self.assertRaises(ValidationError):
                heartbeat(item, ProcessingJob.Stage.LLM_ASSISTANCE, force=True)


@skipUnlessDBFeature("has_select_for_update_skip_locked")
class WorkerConcurrencyTests(TransactionTestCase):
    def test_second_worker_skips_locked_job(self):
        teacher = make_account("worker", Role.TEACHER)
        course = Course.objects.create(code="CS", title="Computing", created_by=teacher)
        first, second = enqueue(course, 1), enqueue(course, 2)

        def other_worker():
            try:
                return claim().pk
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
            ProcessingJob.objects.select_for_update().get(pk=first.pk)
            self.assertEqual(pool.submit(other_worker).result(timeout=10), second.pk)
            self.assertEqual(claim().pk, first.pk)
        self.assertIsNone(claim())
