"""Voice Cloner Worker Agent: outbound HTTPS polling with local XTTS inference.

Run with: python local_worker.py --server-url https://your-voice-cloner-site.example
The first run asks for a one-time pairing code generated from the website's
"Local Worker" panel. A per-device token is saved in the current OS user's
application configuration directory. No inbound listener or tunnel is opened.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import logging
import os
import platform
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from config import LANGUAGES
from modules.worker_protocol import MAX_AUDIO, MAX_OUTPUT, MAX_TEXT, WorkerRequestError, check_wav

LOGGER = logging.getLogger("voice_cloner.worker")
POLL_SECONDS = 5
HEARTBEAT_SECONDS = 20
MAX_JOB_RESPONSE = ((MAX_AUDIO + 2) // 3) * 4 + 256 * 1024
MAX_SMALL_RESPONSE = 64 * 1024


class WorkerAgentError(RuntimeError):
    """A safe, user-facing Worker Agent error."""


class WorkerUnauthorized(WorkerAgentError):
    """The registered device token was revoked or is no longer valid."""


class WorkerNetworkError(WorkerAgentError):
    """A temporary network/server failure; keep the job eligible for lease retry."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def default_config_dir() -> Path:
    """Return the per-user configuration directory on the current OS."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "VoiceCloner"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "VoiceCloner"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "voice-cloner"


def validate_server_url(value: str) -> str:
    value = (value or "").strip().rstrip("/")
    parsed = urlsplit(value)
    local_http = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        parsed.scheme != "https" and not local_http
        or not parsed.hostname
        or parsed.username or parsed.password
        or parsed.query or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        raise WorkerAgentError("The website address must be an HTTPS origin, such as https://your-site.onrender.com.")
    return value


def _multipart_body(fields: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "voice-cloner-" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for field_name, (filename, data, content_type) in fields.items():
        chunks.extend((
            f"--{boundary}\r\n".encode("ascii"),
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("ascii"),
            f"Content-Type: {content_type}\r\n\r\n".encode("ascii"),
            data,
            b"\r\n",
        ))
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class WorkerAgent:
    """Pair once, poll for this user's jobs, and run XTTS on this computer."""

    def __init__(
        self,
        *,
        server_url: str | None = None,
        device: str = "auto",
        poll_seconds: int = POLL_SECONDS,
        config_dir: Path | None = None,
        pairing_code: str | None = None,
        opener=None,
        inference_loader=None,
    ):
        self.config_dir = Path(config_dir) if config_dir else default_config_dir()
        self.config_path = self.config_dir / "worker.json"
        self.device = device
        self.poll_seconds = max(2, min(int(poll_seconds), 60))
        self.explicit_server_url = validate_server_url(server_url) if server_url else None
        self.pairing_code = pairing_code
        self.opener = opener or build_opener(NoRedirect())
        self.inference_loader = inference_loader
        self.server_url = ""
        self.worker_id = ""
        self.access_token = ""
        self._service = None
        self._stop = threading.Event()
        self._active_job_id = None
        self._heartbeat_unauthorized = threading.Event()

    def _read_config(self) -> dict:
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise WorkerAgentError(f"Could not read the saved Worker Agent configuration: {exc}") from exc
        if not isinstance(data, dict):
            raise WorkerAgentError("The saved Worker Agent configuration is invalid.")
        return data

    def _save_config(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.config_dir, 0o700)
        payload = {
            "server_url": self.server_url,
            "worker_id": self.worker_id,
            "access_token": self.access_token,
        }
        temporary = self.config_path.with_suffix(".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        file_mode = 0o600 if os.name != "nt" else 0o666
        descriptor = os.open(temporary, flags, file_mode)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        temporary.replace(self.config_path)

    def _clear_credentials(self) -> None:
        self.access_token = ""
        self.worker_id = ""
        try:
            self.config_path.unlink(missing_ok=True)
        except OSError:
            LOGGER.warning("Could not remove the saved Worker Agent credentials.")

    def _request(self, method: str, path: str, *, payload=None, body=None, content_type=None, timeout=30, response_limit=MAX_SMALL_RESPONSE):
        url = self.server_url + path
        headers = {"Accept": "application/json", "Cache-Control": "no-store"}
        if payload is not None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            content_type = "application/json"
        if body is not None:
            headers["Content-Type"] = content_type or "application/octet-stream"
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                if response.status not in (200, 201, 204):
                    raise WorkerAgentError("The website returned an unexpected response.")
                data = response.read(response_limit + 1)
                if len(data) > response_limit:
                    raise WorkerAgentError("The website response exceeded the expected size limit.")
                if response.status == 204 or not data:
                    return None
                if response.headers.get_content_type() != "application/json":
                    raise WorkerAgentError("The website returned an invalid response format.")
                result = json.loads(data)
                if not isinstance(result, dict):
                    raise WorkerAgentError("The website returned an invalid response.")
                return result
        except HTTPError as exc:
            if exc.code == 401:
                raise WorkerUnauthorized("This computer is no longer paired. Generate a new pairing code on the website and pair it again.") from exc
            if exc.code == 409:
                raise WorkerAgentError("The job was cancelled or is no longer assigned to this computer.") from exc
            if exc.code >= 500 or exc.code == 429:
                raise WorkerNetworkError(f"The website is temporarily unavailable (HTTP {exc.code}); the Agent will retry.") from exc
            raise WorkerAgentError(f"The website rejected a Worker Agent request (HTTP {exc.code}).") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise WorkerNetworkError("The website cannot be reached right now. Check the Internet connection; the Agent will retry.") from exc
        except (ValueError, UnicodeError) as exc:
            raise WorkerAgentError("The website returned invalid JSON.") from exc

    def _pair(self, pairing_code: str) -> None:
        device_name = platform.node().strip() or "My computer"
        platform_name = f"{platform.system()} {platform.machine()}".strip()
        try:
            result = self._request(
                "POST",
                "/api/worker/pair/",
                payload={"pairing_code": pairing_code.strip(), "device_name": device_name, "platform": platform_name},
                response_limit=MAX_SMALL_RESPONSE,
            )
        except WorkerUnauthorized as exc:
            raise WorkerAgentError("The pairing code is invalid, expired, or already used. Generate a new code on the website.") from exc
        if not result or set(result) != {"worker_id", "access_token"}:
            raise WorkerAgentError("The website did not complete device pairing.")
        try:
            uuid.UUID(result["worker_id"])
        except (ValueError, TypeError, AttributeError) as exc:
            raise WorkerAgentError("The website returned an invalid worker identifier.") from exc
        token = result["access_token"]
        if not isinstance(token, str) or len(token) < 40 or not token.isascii():
            raise WorkerAgentError("The website returned an invalid worker credential.")
        self.worker_id = result["worker_id"]
        self.access_token = token
        self._save_config()
        print(f"Paired successfully as {device_name}.")
        print(f"Saved this device's credentials in: {self.config_path}")

    def prepare(self) -> None:
        saved = self._read_config()
        saved_url = saved.get("server_url", "")
        self.server_url = self.explicit_server_url or (validate_server_url(saved_url) if saved_url else "")
        if not self.server_url:
            entered = input("Voice Cloner website address (https://...): ").strip()
            self.server_url = validate_server_url(entered)

        same_server = saved_url.rstrip("/") == self.server_url.rstrip("/")
        if same_server and saved.get("worker_id") and saved.get("access_token"):
            self.worker_id = str(saved["worker_id"])
            self.access_token = str(saved["access_token"])
            try:
                uuid.UUID(self.worker_id)
            except ValueError:
                self._clear_credentials()
        elif saved_url and not same_server:
            # Credentials are scoped to one website. A different site needs a
            # fresh, user-approved pairing rather than reusing the old token.
            self._clear_credentials()

        if not self.access_token:
            code = self.pairing_code or input(
                "Generate a pairing code in the website's Local Worker panel, then paste it here: "
            ).strip()
            if not code:
                raise WorkerAgentError("A pairing code is required to register this computer.")
            self._pair(code)
        elif not same_server:
            self._clear_credentials()
            raise WorkerAgentError("The website address changed. Run the Agent again and pair this computer with the new website.")
        else:
            print(f"Using saved registration for {self.worker_id}.")

    def _load_inference(self):
        if self._service is not None:
            return self._service
        print("Loading XTTS on this computer. The first run may download the model files.", flush=True)
        if self.inference_loader:
            self._service = self.inference_loader(self.device)
        else:
            from modules.tts_engine import load_tts
            self._service = load_tts(device=self.device)
        print(f"XTTS is ready on {self._service.device}.", flush=True)
        return self._service

    def _heartbeat_loop(self, job_id: str, stopped: threading.Event) -> None:
        while not stopped.wait(HEARTBEAT_SECONDS):
            try:
                self._request("POST", "/api/worker/heartbeat/", payload={"job_id": job_id})
            except WorkerUnauthorized:
                self._heartbeat_unauthorized.set()
                return
            except WorkerAgentError:
                # A temporary network problem is retried on the next heartbeat.
                continue

    def _upload_results(self, job_id: str, baseline: bytes, clone: bytes) -> None:
        body, content_type = _multipart_body({
            "baseline_wav": ("baseline.wav", baseline, "audio/wav"),
            "clone_wav": ("clone.wav", clone, "audio/wav"),
        })
        self._request(
            "POST",
            f"/api/worker/jobs/{job_id}/complete/",
            body=body,
            content_type=content_type,
            timeout=240,
            response_limit=MAX_SMALL_RESPONSE,
        )

    def _process_job(self, job: dict) -> None:
        if not isinstance(job, dict):
            raise WorkerAgentError("The website sent an invalid generation job.")

        job_id = job.get("id")
        try:
            uuid.UUID(job_id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise WorkerAgentError("The website sent an invalid job identifier.") from exc

        stopped = threading.Event()
        heartbeat = None
        baseline_path = clone_path = None
        self._heartbeat_unauthorized.clear()
        try:
            if set(job) != {"id", "text", "language", "consent", "reference_wav_base64"}:
                raise WorkerAgentError("The website sent an invalid generation job.")

            text = job["text"]
            language = job["language"]
            if job["consent"] is not True:
                raise WorkerAgentError("The job does not contain the required voice-use confirmation.")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\x00" in text:
                raise WorkerAgentError("The job text is invalid.")
            if language not in LANGUAGES:
                raise WorkerAgentError("The job language is not supported by this application version.")

            encoded = job["reference_wav_base64"]
            if not isinstance(encoded, str) or len(encoded) > ((MAX_AUDIO + 2) // 3) * 4:
                raise WorkerAgentError("The reference audio exceeds the size limit.")
            try:
                reference_audio = base64.b64decode(encoded, validate=True)
                check_wav(reference_audio, reference=True)
            except (ValueError, binascii.Error, WorkerRequestError) as exc:
                raise WorkerAgentError("The job contains an invalid reference WAV.") from exc

            with tempfile.TemporaryDirectory(prefix="voice_cloner_job_") as temp_dir:
                # The website sends a validated, normalized WAV. Do not repeat
                # conversion or require FFmpeg on the user's computer.
                reference_path = Path(temp_dir) / "reference.wav"
                reference_path.write_bytes(reference_audio)

                heartbeat = threading.Thread(
                    target=self._heartbeat_loop,
                    args=(job_id, stopped),
                    name=f"worker-heartbeat-{job_id[:8]}",
                    daemon=True,
                )
                heartbeat.start()
                service = self._load_inference()
                print(f"Generating job {job_id[:8]} on {service.device}...", flush=True)
                baseline_path, clone_path = service.generate_voices(
                    text.strip(), str(reference_path), language
                )
                baseline_path = Path(baseline_path)
                clone_path = Path(clone_path)
                if not baseline_path.is_file() or not clone_path.is_file():
                    raise WorkerAgentError("XTTS did not create both output WAV files.")
                baseline = baseline_path.read_bytes()
                clone = clone_path.read_bytes()
                if len(baseline) > MAX_OUTPUT or len(clone) > MAX_OUTPUT:
                    raise WorkerAgentError("Generated audio exceeds the 25 MB output limit.")
                check_wav(baseline)
                check_wav(clone)
                if self._heartbeat_unauthorized.is_set():
                    raise WorkerUnauthorized("This computer was unpaired while it was generating audio.")
                self._upload_results(job_id, baseline, clone)
                print(f"Job {job_id[:8]} completed. Results are available on the website.", flush=True)

        except WorkerUnauthorized:
            raise
        except WorkerNetworkError:
            # Let the server-side lease expire. The job can then be reclaimed
            # by this Agent or another computer paired to the same account.
            raise
        except Exception as exc:
            LOGGER.exception("Worker Agent could not complete job %s", job_id)
            try:
                self._request("POST", f"/api/worker/jobs/{job_id}/fail/", payload={})
            except WorkerAgentError:
                pass
            print(f"Job {job_id[:8]} failed: {exc}", file=sys.stderr, flush=True)
        finally:
            stopped.set()
            if heartbeat is not None:
                heartbeat.join(timeout=2)
            for output_path in (baseline_path, clone_path):
                if output_path is not None:
                    Path(output_path).unlink(missing_ok=True)

    def run_forever(self, *, once: bool = False) -> int:
        self.prepare()
        print("Worker Agent is running. Keep this window open while using Voice Cloner.", flush=True)
        print("Press Ctrl+C to stop. No public URL or inbound port is required.", flush=True)
        try:
            while not self._stop.is_set():
                try:
                    result = self._request(
                        "POST",
                        "/api/worker/jobs/claim/",
                        payload={},
                        response_limit=MAX_JOB_RESPONSE,
                    )
                    job = result.get("job") if result else None
                    if job is None:
                        if once:
                            return 0
                        time.sleep(self.poll_seconds)
                        continue
                    self._active_job_id = job.get("id") if isinstance(job, dict) else None
                    self._process_job(job)
                    self._active_job_id = None
                    if once:
                        return 0
                except WorkerUnauthorized as exc:
                    self._clear_credentials()
                    print(str(exc), file=sys.stderr)
                    return 2
                except WorkerAgentError as exc:
                    print(str(exc), file=sys.stderr, flush=True)
                    if once:
                        return 1
                    time.sleep(min(self.poll_seconds * 2, 30))
        except KeyboardInterrupt:
            print("Stopping Worker Agent...", flush=True)
        finally:
            self.close()
        return 0

    def close(self) -> None:
        self._stop.set()
        if self._service is not None:
            try:
                self._service.close()
            except Exception:
                LOGGER.exception("Could not close the local XTTS service cleanly.")
            self._service = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-url", help="Public Voice Cloner website origin (HTTPS).")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda", "rocm", "xpu", "mps"), default="auto")
    parser.add_argument("--poll-seconds", type=int, default=POLL_SECONDS)
    parser.add_argument("--pairing-code", help="One-time code generated in the website's Local Worker panel.")
    parser.add_argument("--config-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--once", action="store_true", help="Claim at most one job, then exit (useful for diagnostics).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    server_url = args.server_url or os.environ.get("VOICE_CLONER_SERVER_URL")
    agent = WorkerAgent(
        server_url=server_url,
        device=args.device,
        poll_seconds=args.poll_seconds,
        config_dir=args.config_dir,
        pairing_code=args.pairing_code,
    )
    try:
        return agent.run_forever(once=args.once)
    except WorkerAgentError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        agent.close()
        return 130


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
