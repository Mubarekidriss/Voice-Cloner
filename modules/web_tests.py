"""Django integration tests for user-paired outbound Worker Agent polling.

Run: python manage.py test modules.web_tests -v 2
Only synthetic audio is used; no model is downloaded or loaded.
"""
import array
import base64
import io
import json
import os
from pathlib import Path
from datetime import timedelta
import tempfile
import wave

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import GenerationJob, WorkerDevice


def wav(seconds=7, level=2000):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(22050)
        audio.writeframes(array.array("h", [level, -level] * (22050 * seconds // 2)).tobytes())
    return output.getvalue()


class WorkerQueueWebTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.private = self.root / "private"
        self.media = self.root / "media"
        self.media.mkdir()
        self.normalized = self.root / "normalized.wav"
        self.normalized.write_bytes(wav())
        self.override = override_settings(
            VOICE_INFERENCE_MODE="remote",
            VOICE_WORKER_JOB_LEASE_SECONDS=90,
            PRIVATE_AUDIO_ROOT=self.private,
            MEDIA_ROOT=self.media,
        )
        self.override.enable()
        self.user = get_user_model().objects.create_user(username="synthetic-user", password="pass")
        self.client = Client()
        self.client.force_login(self.user)

    def tearDown(self):
        self.override.disable()
        self.temp.cleanup()

    def post_action(self, action, **extra):
        data = {
            "action": action,
            "consent_ack": "yes",
            "text_input": "A synthetic sentence for the local worker.",
            "language": "English",
        }
        data.update(extra)
        return self.client.post("/", data, follow=True)

    def upload_reference(self):
        return self.post_action(
            "upload",
            reference_audio=SimpleUploadedFile("synthetic.wav", wav(), content_type="audio/wav"),
        )

    def queue_generation(self):
        from unittest.mock import patch
        with patch("modules.views.normalize_audio", return_value=self.normalized):
            response = self.post_action("generate")
        self.assertContains(response, "Generation queued")
        return GenerationJob.objects.get(user=self.user)

    def make_pairing(self):
        code_response = self.client.post("/workers/pairing/")
        self.assertEqual(code_response.status_code, 200)
        code = code_response.json()["code"]
        pair_response = self.client.post(
            "/api/worker/pair/",
            data=json.dumps({
                "pairing_code": code,
                "device_name": "Test computer",
                "platform": "Test OS x86_64",
            }),
            content_type="application/json",
        )
        self.assertEqual(pair_response.status_code, 200, pair_response.content)
        data = pair_response.json()
        return data["worker_id"], data["access_token"], code

    @staticmethod
    def auth(token):
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_pair_code_is_single_use_and_creates_unique_device_token(self):
        worker_id, token, code = self.make_pairing()
        self.assertGreaterEqual(len(token), 40)
        self.assertTrue(WorkerDevice.objects.filter(id=worker_id, user=self.user, is_active=True).exists())
        response = self.client.post(
            "/api/worker/pair/",
            data=json.dumps({"pairing_code": code, "device_name": "Replay", "platform": "Test"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_browser_pairing_code_requires_login(self):
        self.client.logout()
        response = self.client.post("/workers/pairing/")
        self.assertEqual(response.status_code, 302)

    def test_browser_pairing_code_requires_csrf(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.user)
        self.assertEqual(browser.post("/workers/pairing/").status_code, 403)

    def test_agent_pairing_rejects_browser_origin(self):
        response = self.client.post(
            "/api/worker/pair/",
            data=json.dumps({"pairing_code": "x" * 24, "device_name": "Bad", "platform": "Bad"}),
            content_type="application/json",
            HTTP_ORIGIN="https://attacker.invalid",
        )
        self.assertEqual(response.status_code, 403)

    def test_generation_queues_and_worker_claims_only_its_users_job(self):
        self.assertContains(self.upload_reference(), "Voice sample saved")
        job = self.queue_generation()
        self.assertEqual(job.status, GenerationJob.Status.PENDING)

        worker_id, token, _ = self.make_pairing()
        response = self.client.post(
            "/api/worker/jobs/claim/",
            data="{}",
            content_type="application/json",
            **self.auth(token),
        )
        self.assertEqual(response.status_code, 200, response.content)
        claim = response.json()["job"]
        self.assertEqual(claim["id"], str(job.id))
        self.assertTrue(claim["consent"])
        self.assertEqual(claim["text"], job.text)
        self.assertEqual(base64.b64decode(claim["reference_wav_base64"]), wav())

        job.refresh_from_db()
        self.assertEqual(job.status, GenerationJob.Status.PROCESSING)
        self.assertEqual(str(job.worker_id), worker_id)
        self.assertEqual(response.headers["Cache-Control"], "no-store, private, max-age=0")

    def test_other_user_worker_cannot_claim_or_read_the_job(self):
        self.upload_reference()
        job = self.queue_generation()
        other = get_user_model().objects.create_user(username="other-user", password="pass")
        other_client = Client()
        other_client.force_login(other)
        pair = other_client.post("/workers/pairing/").json()
        pair_response = other_client.post(
            "/api/worker/pair/",
            data=json.dumps({"pairing_code": pair["code"], "device_name": "Other", "platform": "Test"}),
            content_type="application/json",
        )
        token = pair_response.json()["access_token"]
        claim = other_client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(token)
        )
        self.assertIsNone(claim.json()["job"])
        self.assertEqual(other_client.get(f"/workers/jobs/{job.id}/status/").status_code, 404)

    def test_worker_completes_job_and_audio_is_private_to_browser_session(self):
        self.upload_reference()
        job = self.queue_generation()
        worker_id, token, _ = self.make_pairing()
        claim = self.client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(token)
        )
        self.assertEqual(claim.status_code, 200)

        complete = self.client.post(
            f"/api/worker/jobs/{job.id}/complete/",
            data={
                "baseline_wav": SimpleUploadedFile("baseline.wav", wav(1, 1000), content_type="audio/wav"),
                "clone_wav": SimpleUploadedFile("clone.wav", wav(2, 3000), content_type="audio/wav"),
            },
            **self.auth(token),
        )
        self.assertEqual(complete.status_code, 200, complete.content)
        job.refresh_from_db()
        self.assertEqual(job.status, GenerationJob.Status.COMPLETED)

        status = self.client.get(f"/workers/jobs/{job.id}/status/")
        self.assertEqual(status.json()["status"], "completed")
        for name, expected in (("baseline", wav(1, 1000)), ("cloned", wav(2, 3000))):
            response = self.client.get(f"/audio/{name}/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), expected)
            self.assertIn("no-store", response["Cache-Control"])
            response.close()

        another_session = Client()
        another_session.force_login(self.user)
        self.assertEqual(another_session.get("/audio/baseline/").status_code, 404)

    def test_claim_updates_online_status_and_revoke_blocks_agent(self):
        worker_id, token, _ = self.make_pairing()
        claim = self.client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(token)
        )
        self.assertEqual(claim.status_code, 200)
        self.assertTrue(self.client.get("/worker-health/").json()["online"])

        response = self.client.post(f"/workers/devices/{worker_id}/revoke/")
        self.assertEqual(response.status_code, 302)
        claim = self.client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(token)
        )
        self.assertEqual(claim.status_code, 401)

    def test_revoking_worker_releases_its_job_for_another_paired_device(self):
        self.upload_reference()
        job = self.queue_generation()
        first_id, first_token, _ = self.make_pairing()
        claim = self.client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(first_token)
        )
        self.assertEqual(claim.json()["job"]["id"], str(job.id))

        self.client.post(f"/workers/devices/{first_id}/revoke/")
        job.refresh_from_db()
        self.assertEqual(job.status, GenerationJob.Status.PENDING)
        self.assertIsNone(job.worker_id)
        self.assertEqual(job.attempts, 0)

        _, second_token, _ = self.make_pairing()
        second_claim = self.client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(second_token)
        )
        self.assertEqual(second_claim.json()["job"]["id"], str(job.id))

    def test_heartbeat_extends_job_lease(self):
        self.upload_reference()
        job = self.queue_generation()
        _, token, _ = self.make_pairing()
        self.client.post("/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(token))
        before = GenerationJob.objects.get(id=job.id).lease_expires_at
        response = self.client.post(
            "/api/worker/heartbeat/",
            data=json.dumps({"job_id": str(job.id)}),
            content_type="application/json",
            **self.auth(token),
        )
        self.assertEqual(response.status_code, 200)
        after = GenerationJob.objects.get(id=job.id).lease_expires_at
        self.assertGreaterEqual(after, before)

    def test_expired_job_lease_can_be_reclaimed(self):
        self.upload_reference()
        job = self.queue_generation()
        _, first_token, _ = self.make_pairing()
        self.client.post("/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(first_token))
        job.refresh_from_db()
        job.lease_expires_at = timezone.now() - timedelta(seconds=1)
        job.save(update_fields=("lease_expires_at",))

        pairing = self.client.post("/workers/pairing/").json()
        second = self.client.post(
            "/api/worker/pair/",
            data=json.dumps({"pairing_code": pairing["code"], "device_name": "Second", "platform": "Test"}),
            content_type="application/json",
        ).json()
        response = self.client.post(
            "/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(second["access_token"])
        )
        self.assertEqual(response.json()["job"]["id"], str(job.id))
        job.refresh_from_db()
        self.assertEqual(str(job.worker_id), second["worker_id"])
        self.assertEqual(job.attempts, 2)

    def test_clear_cancels_job_and_removes_private_audio(self):
        self.upload_reference()
        job = self.queue_generation()
        session = self.client.session
        workspace = self.private / "sessions" / session["voice_cloner_workspace"]
        self.assertTrue(workspace.exists())
        self.post_action("clear")
        job.refresh_from_db()
        self.assertEqual(job.status, GenerationJob.Status.CANCELLED)
        self.assertFalse(workspace.exists())

    def test_generation_without_consent_is_rejected(self):
        self.upload_reference()
        response = self.post_action("generate", consent_ack="")
        self.assertContains(response, "Please confirm")
        self.assertFalse(GenerationJob.objects.exists())

    def test_bad_or_missing_worker_token_is_rejected(self):
        for headers in ({}, self.auth("not-a-valid-token")):
            response = self.client.post(
                "/api/worker/jobs/claim/", data="{}", content_type="application/json", **headers
            )
            self.assertEqual(response.status_code, 401)

    def test_malformed_result_upload_is_rejected_without_marking_complete(self):
        self.upload_reference()
        job = self.queue_generation()
        _, token, _ = self.make_pairing()
        self.client.post("/api/worker/jobs/claim/", data="{}", content_type="application/json", **self.auth(token))
        response = self.client.post(
            f"/api/worker/jobs/{job.id}/complete/",
            data={
                "baseline_wav": SimpleUploadedFile("baseline.wav", b"bad"),
                "clone_wav": SimpleUploadedFile("clone.wav", wav(1)),
            },
            **self.auth(token),
        )
        self.assertEqual(response.status_code, 400)
        job.refresh_from_db()
        self.assertEqual(job.status, GenerationJob.Status.PROCESSING)
        workspace = self.private / "sessions" / job.workspace_id
        self.assertFalse((workspace / "baseline.wav").exists())
        self.assertFalse((workspace / "cloned.wav").exists())

    def test_job_status_requires_owning_user(self):
        self.upload_reference()
        job = self.queue_generation()
        self.client.logout()
        self.assertEqual(self.client.get(f"/workers/jobs/{job.id}/status/").status_code, 302)
