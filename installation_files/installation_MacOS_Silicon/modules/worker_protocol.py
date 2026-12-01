"""Small, dependency-free validation shared by the web API and Worker Agent."""
from __future__ import annotations

import io
import wave

MAX_AUDIO = 25 * 1024 * 1024
MAX_OUTPUT = 25 * 1024 * 1024
MAX_TEXT = 2000


class WorkerRequestError(ValueError):
    """A request or audio file violates the Worker Agent protocol."""


def check_wav(data: bytes, *, reference: bool = False) -> None:
    """Validate uncompressed PCM WAV structure and duration."""
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            rate = audio.getframerate()
            duration = audio.getnframes() / rate if rate else 0
            if (
                audio.getcomptype() != "NONE"
                or not audio.readframes(1)
                or not 1 <= audio.getnchannels() <= 2
                or audio.getsampwidth() not in (1, 2, 3, 4)
                or not 8000 <= rate <= 192000
            ):
                raise WorkerRequestError("A readable PCM WAV is required.")
            if reference and not 6 <= duration <= 30:
                raise WorkerRequestError("Reference duration must be 6 to 30 seconds.")
            if not reference and duration <= 0:
                raise WorkerRequestError("Generated audio is empty.")
            expected = audio.getnframes() * audio.getnchannels() * audio.getsampwidth()
            actual = len(audio.readframes(audio.getnframes()))
            frame_bytes = audio.getnchannels() * audio.getsampwidth()
            if expected > len(data) or actual < max(0, expected - frame_bytes):
                raise WorkerRequestError("WAV data is truncated.")
    except (wave.Error, EOFError, OSError, ZeroDivisionError) as exc:
        raise WorkerRequestError("A readable PCM WAV is required.") from exc
