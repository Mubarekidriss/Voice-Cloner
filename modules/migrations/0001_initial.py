# Generated for the Worker Agent queue and device registry.
import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    initial = True

    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]

    operations = [
        migrations.CreateModel(
            name="WorkerDevice",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=120)),
                ("platform", models.CharField(blank=True, max_length=80)),
                ("token_hash", models.CharField(max_length=64, unique=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("last_seen", models.DateTimeField(blank=True, null=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="voice_cloner_workers", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-last_seen", "-created_at")},
        ),
        migrations.CreateModel(
            name="WorkerPairingCode",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("code_hash", models.CharField(max_length=64, unique=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("expires_at", models.DateTimeField()),
                ("used_at", models.DateTimeField(blank=True, null=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="voice_cloner_pairing_codes", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="GenerationJob",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("workspace_id", models.CharField(max_length=32)),
                ("text", models.CharField(max_length=2000)),
                ("language", models.CharField(max_length=64)),
                ("status", models.CharField(choices=[("pending", "Waiting for worker"), ("processing", "Generating"), ("completed", "Completed"), ("failed", "Failed"), ("cancelled", "Cancelled")], default="pending", max_length=16)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("error_message", models.CharField(blank=True, max_length=500)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("lease_expires_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("consent_acknowledged_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="voice_cloner_jobs", to=settings.AUTH_USER_MODEL)),
                ("worker", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="generation_jobs", to="modules.workerdevice")),
            ],
            options={"ordering": ("created_at",)},
        ),
        migrations.AddIndex(
            model_name="workerdevice",
            index=models.Index(fields=["user", "is_active", "last_seen"], name="modules_work_user_id_6a3a7c_idx"),
        ),
        migrations.AddIndex(
            model_name="workerpairingcode",
            index=models.Index(fields=["user", "expires_at", "used_at"], name="modules_work_user_id_0a6d6b_idx"),
        ),
        migrations.AddIndex(
            model_name="generationjob",
            index=models.Index(fields=["user", "status", "created_at"], name="modules_gen_user_id_23608b_idx"),
        ),
        migrations.AddIndex(
            model_name="generationjob",
            index=models.Index(fields=["status", "lease_expires_at"], name="modules_gen_status_8d7f5c_idx"),
        ),
    ]
