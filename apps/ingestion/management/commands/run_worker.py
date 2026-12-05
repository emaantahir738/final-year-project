import logging
import time

from django.core.management.base import BaseCommand, CommandError

from apps.ingestion.services.jobs import claim_next_job, process_job, recover_stale_jobs
from apps.ingestion.worker import WorkerLock

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the local persistent PDF extraction worker."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process at most one eligible job and exit.")

    def handle(self, *args, **options):
        lock = WorkerLock()
        if not lock.acquire():
            raise CommandError("Another document worker already holds the local worker lock.")
        logger.info("Document worker started")
        try:
            recover_stale_jobs()
            while True:
                job = claim_next_job()
                if job:
                    process_job(job)
                    if options["once"]:
                        break
                elif options["once"]:
                    self.stdout.write("No eligible jobs.")
                    break
                else:
                    time.sleep(2)
        except KeyboardInterrupt:
            self.stdout.write("Worker stopping.")
        finally:
            lock.release()
            logger.info("Document worker stopped")
