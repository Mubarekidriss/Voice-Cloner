"""Database records for per-user local Worker Agents and queued generations."""
from __future__ import annotations

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class WorkerDevice(models.Model):
    """A computer explicitly paired by one signed-in website user."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="voice_cloner_workers",
    )
    name = models.CharField(max_length=120)
    platform = models.CharField(max_length=80, blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-last_seen", "-created_at")
        indexes = [models.Index(fields=("user", "is_active", "last_seen"))]

    @property
    def is_online(self) -> bool:
        if not self.is_active or self.last_seen is None:
            return False
        return self.last_seen >= timezone.now() - timedelta(seconds=90)

    def __str__(self) -> str:
        return f"{self.name} ({self.user})"


class WorkerPairingCode(models.Model):
    """A short-lived, single-use code displayed only to the signed-in user."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="voice_cloner_pairing_codes",
    )
    code_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=("user", "expires_at", "used_at"))]


class GenerationJob(models.Model):
    """A queued XTTS job that may only be claimed by the owning user's worker."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for worker"
        PROCESSING = "processing", "Generating"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="voice_cloner_jobs",
    )
    worker = models.ForeignKey(
        WorkerDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generation_jobs",
    )
    workspace_id = models.CharField(max_length=32)
    text = models.CharField(max_length=2000)
    language = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    error_message = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    consent_acknowledged_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(fields=("user", "status", "created_at")),
            models.Index(fields=("status", "lease_expires_at")),
        ]

    def __str__(self) -> str:
        return f"{self.id} ({self.status})"
