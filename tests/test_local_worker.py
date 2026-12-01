"""Worker Agent tests use fake website responses and synthetic audio only."""
import array
import base64
from email.message import Message
from pathlib import Path
import json
import uuid
import wave
from urllib.error import HTTPError

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_worker


def wav(seconds=7, level=2000):
    import io
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(22050)
        audio.writeframes(array.array("h", [level, -level] * (22050 * seconds // 2)).tobytes())
    return output.getvalue()


class FakeResponse:
    status = 200

    def __init__(self, payload):
        self.data = json.dumps(payload).encode()
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, amount=-1):
        if amount is None or amount < 0:
            return self.data
        data, self.data = self.data[:amount], self.data[amount:]
        return data


class FakeService:
    device = "cpu"

    def __init__(self, output_dir):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.closed = False
        self.calls = []

    def generate_voices(self, text, reference_audio, language):
        self.calls.append((text, reference_audio, language))
        baseline = self.output_dir / "baseline.wav"
        clone = self.output_dir / "clone.wav"
        baseline.write_bytes(wav(1, 1000))
        clone.write_bytes(wav(2, 3000))
        return str(baseline), str(clone)

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, job, *, unauthorized_claim=False):
        self.job = job
        self.unauthorized_claim = unauthorized_claim
        self.calls = []
        self.completed_body = None

    def open(self, request, timeout=30):
        path = request.full_url.split(".invalid", 1)[-1]
        self.calls.append((request.get_method(), path, dict(request.header_items())))
        if path == "/api/worker/pair/":
            return FakeResponse({"worker_id": str(uuid.uuid4()), "access_token": "a" * 64})
        if path == "/api/worker/jobs/claim/":
            if self.unauthorized_claim:
                raise HTTPError(request.full_url, 401, "Unauthorized", Message(), None)
            return FakeResponse({"job": self.job})
        if path.endswith("/complete/"):
            self.completed_body = request.data
            return FakeResponse({"ok": True})
        if path.endswith("/fail/") or path == "/api/worker/heartbeat/":
            return FakeResponse({"ok": True})
        raise AssertionError(f"Unexpected endpoint: {path}")


def test_validate_server_url_requires_https_except_loopback():
    assert local_worker.validate_server_url("https://example.invalid/") == "https://example.invalid"
    assert local_worker.validate_server_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    for invalid in (
        "http://example.invalid",
        "https://user:pass@example.invalid",
        "https://example.invalid/path",
        "https://example.invalid/?token=bad",
        "file:///tmp/voice-cloner",
    ):
        with pytest.raises(local_worker.WorkerAgentError):
            local_worker.validate_server_url(invalid)


def test_worker_agent_pairs_polls_generates_and_uploads(tmp_path):
    job = {
        "id": str(uuid.uuid4()),
        "text": "Test the local Worker Agent.",
        "language": "English",
        "consent": True,
        "reference_wav_base64": base64.b64encode(wav()).decode("ascii"),
    }
    opener = FakeOpener(job)
    service = FakeService(tmp_path / "model-output")
    agent = local_worker.WorkerAgent(
        server_url="https://voice-cloner.invalid",
        pairing_code="pairing-code-that-is-long-enough",
        config_dir=tmp_path / "config",
        opener=opener,
        inference_loader=lambda device: service,
    )

    assert agent.run_forever(once=True) == 0
    assert service.calls and service.calls[0][0] == "Test the local Worker Agent."
    assert service.calls[0][2] == "English"
    assert service.closed
    assert (tmp_path / "config" / "worker.json").is_file()
    saved = json.loads((tmp_path / "config" / "worker.json").read_text())
    assert saved["server_url"] == "https://voice-cloner.invalid"
    assert saved["access_token"] == "a" * 64
    assert opener.completed_body is not None
    assert b'filename="baseline.wav"' in opener.completed_body
    assert b'filename="clone.wav"' in opener.completed_body
    assert any(path == "/api/worker/jobs/claim/" for _, path, _ in opener.calls)
    assert any(path.endswith("/complete/") for _, path, _ in opener.calls)


def test_worker_agent_reuses_saved_device_registration(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    worker_id = str(uuid.uuid4())
    (config / "worker.json").write_text(json.dumps({
        "server_url": "https://voice-cloner.invalid",
        "worker_id": worker_id,
        "access_token": "b" * 64,
    }))
    agent = local_worker.WorkerAgent(
        config_dir=config,
        opener=FakeOpener({"job": None}),
    )
    agent.prepare()
    assert agent.worker_id == worker_id
    assert agent.access_token == "b" * 64


def test_revoked_worker_token_is_removed(tmp_path):
    opener = FakeOpener({"job": None}, unauthorized_claim=True)
    agent = local_worker.WorkerAgent(
        server_url="https://voice-cloner.invalid",
        pairing_code="pairing-code-that-is-long-enough",
        config_dir=tmp_path / "config",
        opener=opener,
    )
    assert agent.run_forever(once=True) == 2
    assert not (tmp_path / "config" / "worker.json").exists()


def test_multipart_body_has_two_wav_fields():
    body, content_type = local_worker._multipart_body({
        "baseline_wav": ("baseline.wav", b"base", "audio/wav"),
        "clone_wav": ("clone.wav", b"clone", "audio/wav"),
    })
    assert content_type.startswith("multipart/form-data; boundary=")
    assert b'name="baseline_wav"; filename="baseline.wav"' in body
    assert b'name="clone_wav"; filename="clone.wav"' in body
    assert body.endswith(b"--" + content_type.split("boundary=", 1)[1].encode() + b"--\r\n")


def test_invalid_or_unconsented_job_is_reported_to_the_server(tmp_path):
    bad_job = {
        "id": str(uuid.uuid4()),
        "text": "No consent",
        "language": "English",
        "consent": False,
        "reference_wav_base64": base64.b64encode(wav()).decode(),
    }
    opener = FakeOpener(bad_job)
    agent = local_worker.WorkerAgent(
        server_url="https://voice-cloner.invalid",
        config_dir=tmp_path / "config",
        opener=opener,
    )
    agent.server_url = "https://voice-cloner.invalid"
    agent.access_token = "a" * 64
    agent._process_job(bad_job)
    assert any(path.endswith("/fail/") for _, path, _ in opener.calls)
