import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import AsyncMock, patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.support import AccountTestCase, Role, make_account
from apps.courses.models import Course, Document
from apps.courses.storage import PrivateDocumentStorage
from .management.commands.process_handouts import claim, recover_stale_jobs
from .models import ProcessingJob
from .services.handouts import HANDOUT_VERSION, JobCancelled, heartbeat, import_handout, save_outline
from .test_handouts import handout


def enqueue(course, index):
    document = course.documents.create(
        uploaded_by=course.created_by, original_filename="notes.pdf", file="notes.pdf",
        file_size=100, total_pages=1, file_hash=f"{index:064x}", processing_version=HANDOUT_VERSION,
    )
    return document.processing_jobs.create()


class WorkerRecoveryTests(AccountTestCase):
    def test_late_result_cannot_recreate_deleted_material(self):
        teacher = make_account("worker", Role.TEACHER)
        course = Course.objects.create(code="CS", title="Computing", created_by=teacher)
        enqueue(course, 1)
        worker = claim()
        course.documents.get().delete()
        with self.assertRaises(JobCancelled):
            save_outline(worker, [], [])
        self.assertFalse(course.documents.exists())
        self.assertFalse(course.lectures.exists())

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


@override_settings(OPENAI_API_KEY="test", HANDOUT_QUEUE=True)
class DeleteDuringGenerationTests(TransactionTestCase):
    def test_delete_interrupts_request(self):
        self.exercise_cancellation(queued=True)

    @override_settings(HANDOUT_QUEUE=False)
    def test_delete_interrupts_synchronous_upload(self):
        self.exercise_cancellation(queued=False)

    def test_course_delete_interrupts_request(self):
        self.exercise_cancellation(queued=True, delete_course=True)

    def exercise_cancellation(self, *, queued, delete_course=False):
        teacher = make_account("teacher", Role.TEACHER)
        self.client.force_login(teacher)
        course = Course.objects.create(code="CS", title="Computing", created_by=teacher)
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(PRIVATE_MEDIA_ROOT=root))
        self.enterContext(patch.object(Document._meta.get_field("file"), "storage", PrivateDocumentStorage()))
        started, cancelled = Event(), Event()

        async def slow_response(**kwargs):
            started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        client = self.enterContext(patch("apps.ingestion.services.handouts.AsyncOpenAI"))
        parse = AsyncMock(side_effect=slow_response)
        client.return_value.__aenter__.return_value.responses.parse = parse
        upload = handout()
        if queued:
            import_handout(course, teacher, upload)

        def process():
            try:
                if queued:
                    call_command("process_handouts", once=True)
                else:
                    with self.assertRaises(JobCancelled):
                        import_handout(course, teacher, upload)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(process)
            self.assertTrue(started.wait(5))
            doc = course.documents.get(status=Document.Status.PROCESSING)
            path = Path(doc.file.path)
            self.assertTrue(path.exists())
            if delete_course:
                response = self.client.post(reverse("courses:course_delete", args=[course.pk]), {"confirm": "delete"})
                self.assertRedirects(response, reverse("courses:course_list"))
                self.assertFalse(Course.objects.filter(pk=course.pk).exists())
            else:
                response = self.client.post(reverse("courses:document_delete", args=[doc.pk]), {"confirm": "delete"})
                self.assertRedirects(response, reverse("courses:document_list"))
            work.result(timeout=5)
        self.assertTrue(cancelled.is_set())
        parse.assert_awaited_once()
        self.assertFalse(path.exists())
        self.assertFalse(course.documents.exists())
        self.assertFalse(ProcessingJob.objects.exists())
        self.assertFalse(course.lectures.exists())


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
