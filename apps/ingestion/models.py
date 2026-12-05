from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Job(models.Model):
    class Kind(models.TextChoices):
        EXTRACT_HANDOUT = "EXTRACT_HANDOUT", "Extract handout"

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        RUNNING = "RUNNING", "Running"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"

    kind = models.CharField(max_length=32, choices=Kind.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    payload = models.JSONField(default=dict)
    idempotency_key = models.CharField(max_length=128, unique=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="requested_jobs"
    )
    attempts = models.PositiveIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    safe_error = models.TextField(blank=True)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(fields=("status", "available_at", "created_at"), name="ingestion_job_queue_idx"),
            models.Index(fields=("status", "heartbeat_at"), name="ingestion_job_heartbeat_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(attempts__gte=0), name="ingestion_job_attempts_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if not isinstance(self.payload, dict):
            from django.core.exceptions import ValidationError
            raise ValidationError({"payload": "Job payload must be an object."})
        if self.kind == self.Kind.EXTRACT_HANDOUT:
            document_id = self.payload.get("document_id")
            if (
                set(self.payload) != {"document_id"}
                or not isinstance(document_id, int)
                or isinstance(document_id, bool)
                or document_id <= 0
            ):
                from django.core.exceptions import ValidationError
                raise ValidationError({"payload": "Handout extraction jobs require a positive document_id."})

    @property
    def document_id(self):
        return self.payload.get("document_id")
