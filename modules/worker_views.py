"""Browser and Worker Agent endpoints for pairing, polling, and job delivery."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import connection, transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import GenerationJob, WorkerDevice, WorkerPairingCode
from .worker_protocol import MAX_AUDIO, MAX_OUTPUT, WorkerRequestError, check_wav

PAIRING_CODE_TTL_SECONDS = 300
ONLINE_SECONDS = 90
MAX_JOB_ATTEMPTS = 3


def _no_store(response):
    response["Cache-Control"] = "no-store, private, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _json_body(request, *, maximum=16 * 1024):
    length = request.META.get("CONTENT_LENGTH")
    if not length or not length.isdigit() or int(length) > maximum:
        raise ValueError("Request body is missing or too large.")
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("A valid JSON request is required.") from exc
    if not isinstance(data, dict):
        raise ValueError("A JSON object is required.")
    return data


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _authenticate_worker(request):
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization[7:]
    if not token or len(token) > 256 or not token.isascii():
        return None
    digest = _token_hash(token)
    device = WorkerDevice.objects.select_related("user").filter(
        token_hash=digest,
        is_active=True,
    ).first()
    if not device or not hmac.compare_digest(device.token_hash, digest):
        return None
    return device


def _workspace_for_job(job: GenerationJob) -> Path:
    """Resolve a job's existing private session workspace without trusting paths."""
    if not re.fullmatch(r"[a-f0-9]{32}", job.workspace_id):
        raise FileNotFoundError("Invalid workspace identifier.")

    root = Path(settings.PRIVATE_AUDIO_ROOT).resolve()
    media_root = Path(settings.MEDIA_ROOT).resolve()
    if root == media_root or media_root in root.parents:
        raise RuntimeError("Private audio storage must be outside MEDIA_ROOT.")

    sessions = root / "sessions"
    workspace = sessions / job.workspace_id
    if sessions.is_symlink() or workspace.is_symlink() or not workspace.is_dir():
        raise FileNotFoundError("The private audio workspace is no longer available.")

    resolved_sessions = sessions.resolve()
    resolved_workspace = workspace.resolve()
    if resolved_workspace.parent != resolved_sessions:
        raise FileNotFoundError("Invalid private audio workspace.")
    return resolved_workspace


def _agent_error(message, status=400):
    return _no_store(JsonResponse({"error": message}, status=status))


@login_required
@require_POST
def create_pairing_code(request):
    """Create a single-use code for the current account's local Worker Agent."""
    WorkerPairingCode.objects.filter(user=request.user).delete()
    code = secrets.token_urlsafe(18)
    WorkerPairingCode.objects.create(
        user=request.user,
        code_hash=_token_hash(code),
        expires_at=timezone.now() + timedelta(seconds=PAIRING_CODE_TTL_SECONDS),
    )
    return _no_store(JsonResponse({"code": code, "expires_in": PAIRING_CODE_TTL_SECONDS}))


@login_required
@require_POST
def revoke_device(request, device_id):
    device = get_object_or_404(WorkerDevice, id=device_id, user=request.user)
    with transaction.atomic():
        device.is_active = False
        device.save(update_fields=("is_active",))
        GenerationJob.objects.filter(
            worker=device,
            status=GenerationJob.Status.PROCESSING,
        ).update(
            status=GenerationJob.Status.PENDING,
            worker=None,
            attempts=0,
            lease_expires_at=None,
            error_message="The assigned Worker Agent was revoked; this job is available to another paired device.",
        )
    return redirect("voice_cloner_home")


@login_required
@require_GET
def worker_status(request):
    now = timezone.now()
    devices = WorkerDevice.objects.filter(user=request.user, is_active=True)
    items = [
        {
            "id": str(device.id),
            "name": device.name,
            "platform": device.platform,
            "online": bool(device.last_seen and device.last_seen >= now - timedelta(seconds=ONLINE_SECONDS)),
            "last_seen": device.last_seen.isoformat() if device.last_seen else None,
        }
        for device in devices
    ]
    return _no_store(JsonResponse({"online": any(item["online"] for item in items), "devices": items}))


@login_required
@require_GET
def job_status(request, job_id):
    job = get_object_or_404(GenerationJob, id=job_id, user=request.user)
    return _no_store(JsonResponse({
        "id": str(job.id),
        "status": job.status,
        "error": job.error_message,
    }))


@csrf_exempt
@require_POST
def pair_agent(request):
    """Consume a website-generated pairing code and issue a per-device token."""
    if request.headers.get("Origin"):
        return _agent_error("Browser-origin requests are not accepted.", 403)
    try:
        data = _json_body(request)
    except ValueError as exc:
        return _agent_error(str(exc))

    if set(data) != {"pairing_code", "device_name", "platform"}:
        return _agent_error("Send pairing_code, device_name and platform.")

    code = data["pairing_code"]
    name = data["device_name"]
    platform = data["platform"]
    if not isinstance(code, str) or not 16 <= len(code) <= 128 or not code.isascii():
        return _agent_error("The pairing code is invalid or expired.", 401)
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        return _agent_error("A device name of 1 to 120 characters is required.")
    if not isinstance(platform, str) or len(platform) > 80:
        return _agent_error("The platform field is invalid.")

    now = timezone.now()
    with transaction.atomic():
        pairing = WorkerPairingCode.objects.select_for_update().filter(
            code_hash=_token_hash(code),
            used_at__isnull=True,
            expires_at__gt=now,
        ).select_related("user").first()
        if pairing is None:
            return _agent_error("The pairing code is invalid, expired, or already used.", 401)

        token = secrets.token_urlsafe(48)
        device = WorkerDevice.objects.create(
            user=pairing.user,
            name=name.strip(),
            platform=platform.strip()[:80],
            token_hash=_token_hash(token),
            last_seen=now,
        )
        pairing.used_at = now
        pairing.save(update_fields=("used_at",))

    return _no_store(JsonResponse({"worker_id": str(device.id), "access_token": token}))


@csrf_exempt
@require_POST
def claim_job(request):
    """Update the worker's heartbeat and atomically lease the next user job."""
    device = _authenticate_worker(request)
    if device is None:
        return _agent_error("Worker authentication failed. Pair this computer again.", 401)

    now = timezone.now()
    lease_seconds = settings.VOICE_WORKER_JOB_LEASE_SECONDS
    with transaction.atomic():
        # Recheck under a row lock: revocation may happen after token
        # authentication but before this request starts its transaction.
        locked_device = WorkerDevice.objects.select_for_update().filter(
            id=device.id,
            is_active=True,
        ).first()
        if locked_device is None:
            return _agent_error("This Worker Agent has been revoked.", 401)
        locked_device.last_seen = now
        locked_device.save(update_fields=("last_seen",))
        GenerationJob.objects.filter(
            user=locked_device.user,
            status=GenerationJob.Status.PROCESSING,
            lease_expires_at__lt=now,
            attempts__gte=MAX_JOB_ATTEMPTS,
        ).update(
            status=GenerationJob.Status.FAILED,
            lease_expires_at=None,
            error_message="The local worker stopped responding repeatedly. Start the Agent and submit a new generation request.",
        )
        jobs = GenerationJob.objects.filter(user=locked_device.user).filter(
            Q(status=GenerationJob.Status.PENDING, attempts__lt=MAX_JOB_ATTEMPTS)
            | Q(status=GenerationJob.Status.PROCESSING, lease_expires_at__lt=now, attempts__lt=MAX_JOB_ATTEMPTS)
        ).order_by("created_at")
        if connection.features.has_select_for_update_skip_locked:
            jobs = jobs.select_for_update(skip_locked=True)
        elif connection.features.has_select_for_update:
            jobs = jobs.select_for_update()
        job = jobs.first()
        if job is None:
            return _no_store(JsonResponse({"job": None}))

        try:
            workspace = _workspace_for_job(job)
            reference_path = workspace / "normalized.wav"
            if reference_path.is_symlink() or not reference_path.is_file():
                raise FileNotFoundError("The normalized reference audio is unavailable.")
            if not 0 < reference_path.stat().st_size <= MAX_AUDIO:
                raise WorkerRequestError("Reference audio exceeds the size limit.")
            reference_audio = reference_path.read_bytes()
            check_wav(reference_audio, reference=True)
        except (OSError, RuntimeError, WorkerRequestError):
            job.status = GenerationJob.Status.FAILED
            job.error_message = "The reference audio is no longer available. Upload it again and retry."
            job.lease_expires_at = None
            job.save(update_fields=("status", "error_message", "lease_expires_at"))
            return _no_store(JsonResponse({"job": None, "message": job.error_message}))

        job.status = GenerationJob.Status.PROCESSING
        job.worker = locked_device
        job.attempts += 1
        job.started_at = job.started_at or now
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.error_message = ""
        job.save(update_fields=(
            "status", "worker", "attempts", "started_at", "lease_expires_at", "error_message"
        ))

    return _no_store(JsonResponse({"job": {
        "id": str(job.id),
        "text": job.text,
        "language": job.language,
        "consent": True,
        "reference_wav_base64": base64.b64encode(reference_audio).decode("ascii"),
    }}))


@csrf_exempt
@require_POST
def worker_heartbeat(request):
    device = _authenticate_worker(request)
    if device is None:
        return _agent_error("Worker authentication failed. Pair this computer again.", 401)
    try:
        data = _json_body(request)
    except ValueError as exc:
        return _agent_error(str(exc))
    if set(data) - {"job_id"}:
        return _agent_error("Only job_id is accepted.")

    now = timezone.now()
    with transaction.atomic():
        locked_device = WorkerDevice.objects.select_for_update().filter(
            id=device.id,
            is_active=True,
        ).first()
        if locked_device is None:
            return _agent_error("This Worker Agent has been revoked.", 401)
        locked_device.last_seen = now
        locked_device.save(update_fields=("last_seen",))

        job_id = data.get("job_id")
        if job_id is not None:
            try:
                job_id = uuid.UUID(job_id)
            except (ValueError, TypeError, AttributeError):
                return _agent_error("job_id must be a valid job UUID.")
            updated = GenerationJob.objects.filter(
                id=job_id,
                worker=locked_device,
                status=GenerationJob.Status.PROCESSING,
            ).update(
                lease_expires_at=now + timedelta(seconds=settings.VOICE_WORKER_JOB_LEASE_SECONDS)
            )
            if not updated:
                return _agent_error("The job is no longer assigned to this worker.", 409)
    return _no_store(JsonResponse({"ok": True}))


def _prepare_result_file(uploaded, destination: Path, workspace: Path) -> Path:
    if uploaded.size <= 0 or uploaded.size > MAX_OUTPUT:
        raise WorkerRequestError("Generated audio exceeds the size limit or is empty.")
    data = uploaded.read()
    check_wav(data)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{destination.stem}-", suffix=".tmp", dir=workspace, delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        return temporary
    except BaseException:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


@csrf_exempt
@require_POST
def complete_job(request, job_id):
    device = _authenticate_worker(request)
    if device is None:
        return _agent_error("Worker authentication failed. Pair this computer again.", 401)

    if set(request.FILES) != {"baseline_wav", "clone_wav"} or request.POST:
        return _agent_error("Upload baseline_wav and clone_wav files only.")

    temporary_paths = []
    workspace = None
    try:
        # Lock the device before the job, matching revoke_device's lock order.
        # This makes revocation and completion mutually exclusive: a revoked
        # worker cannot commit results after the revocation transaction wins.
        with transaction.atomic():
            locked_device = WorkerDevice.objects.select_for_update().filter(
                id=device.id,
                is_active=True,
            ).first()
            if locked_device is None:
                return _agent_error("This Worker Agent has been revoked.", 401)

            job = GenerationJob.objects.select_for_update().filter(
                id=job_id,
                user=locked_device.user,
                worker=locked_device,
                status=GenerationJob.Status.PROCESSING,
            ).first()
            if job is None:
                return _agent_error("The job is no longer assigned to this worker.", 409)

            workspace = _workspace_for_job(job)
            baseline_temp = _prepare_result_file(
                request.FILES["baseline_wav"], workspace / "baseline.wav", workspace
            )
            temporary_paths.append(baseline_temp)
            clone_temp = _prepare_result_file(
                request.FILES["clone_wav"], workspace / "cloned.wav", workspace
            )
            temporary_paths.append(clone_temp)

            # Hold the job row lock until both files and the terminal state are
            # committed. A simultaneous cancel/new-generation request either
            # wins first (and this upload is rejected) or runs after completion.
            baseline_temp.replace(workspace / "baseline.wav")
            clone_temp.replace(workspace / "cloned.wav")
            temporary_paths.clear()

            now = timezone.now()
            job.status = GenerationJob.Status.COMPLETED
            job.completed_at = now
            job.lease_expires_at = None
            job.error_message = ""
            job.save(update_fields=("status", "completed_at", "lease_expires_at", "error_message"))

            locked_device.last_seen = now
            locked_device.save(update_fields=("last_seen",))

    except (OSError, RuntimeError, WorkerRequestError):
        for temporary in temporary_paths:
            temporary.unlink(missing_ok=True)
        if workspace is not None:
            (workspace / "baseline.wav").unlink(missing_ok=True)
            (workspace / "cloned.wav").unlink(missing_ok=True)
        return _agent_error("The generated WAV files could not be validated or saved.", 400)

    os.utime(workspace, None)
    return _no_store(JsonResponse({"ok": True}))


@csrf_exempt
@require_POST
def fail_job(request, job_id):
    device = _authenticate_worker(request)
    if device is None:
        return _agent_error("Worker authentication failed. Pair this computer again.", 401)
    with transaction.atomic():
        locked_device = WorkerDevice.objects.select_for_update().filter(
            id=device.id,
            is_active=True,
        ).first()
        if locked_device is None:
            return _agent_error("This Worker Agent has been revoked.", 401)
        updated = GenerationJob.objects.filter(
            id=job_id,
            user=locked_device.user,
            worker=locked_device,
            status=GenerationJob.Status.PROCESSING,
        ).update(
            status=GenerationJob.Status.FAILED,
            error_message="The local worker could not complete generation. Check its console for details.",
            lease_expires_at=None,
        )
        if not updated:
            return _agent_error("The job is no longer assigned to this worker.", 409)
    return _no_store(JsonResponse({"ok": True}))

