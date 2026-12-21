"""Strict audio upload validation (extension, magic-byte signature, size) & temp file helper."""

import io
import os
import re
import tempfile
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePath

from backend.documind.core.constants import ALLOWED_AUDIO_EXTENSIONS
from backend.documind.core.exceptions import BadRequestError, PayloadTooLargeError

_UNSAFE_AUDIO_CHARS_RE = re.compile(r"[^\w.\- ]+")

_CANONICAL_AUDIO_MIME: dict[str, str] = {
    ".webm": "audio/webm",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".ogg": "audio/ogg",
}


@dataclass(frozen=True)
class ValidatedAudio:
    """Validated audio upload metadata ready for temporary transcription only."""

    filename: str
    extension: str
    content_type: str
    size_bytes: int
    duration_hint: float | None
    data: bytes


def _sanitize_audio_filename(raw_filename: str | None) -> str:
    if not raw_filename:
        raise BadRequestError("Uploaded audio must have a valid filename.")
    basename = raw_filename.replace("\\", "/").split("/")[-1].strip()
    basename = basename.replace("\x00", "")
    basename = _UNSAFE_AUDIO_CHARS_RE.sub("_", basename).strip(" .")
    if not basename:
        raise BadRequestError("Uploaded audio must have a valid filename.")
    return basename[:160]


def _is_mp3_frame_header(data: bytes) -> bool:
    if len(data) < 2:
        return False
    # MPEG sync word: 11 set bits (0xFF followed by top 3 bits 0b111)
    return data[0] == 0xFF and (data[1] & 0xE0) == 0xE0


def _verify_audio_signature(extension: str, data: bytes) -> None:
    if extension == ".webm":
        if not data.startswith(b"\x1a\x45\xdf\xa3"):
            raise BadRequestError("File content does not match a valid WebM signature.")
    elif extension == ".wav":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise BadRequestError("File content does not match a valid WAV signature.")
    elif extension == ".mp3":
        if not (data.startswith(b"ID3") or _is_mp3_frame_header(data)):
            raise BadRequestError("File content does not match a valid MP3 signature.")
    elif extension == ".ogg":
        if not data.startswith(b"OggS"):
            raise BadRequestError("File content does not match a valid OGG signature.")
    elif extension in {".m4a", ".mp4"} and (len(data) < 12 or data[4:8] != b"ftyp"):
        raise BadRequestError("File content does not match a valid MP4/M4A signature.")


def _extract_wav_duration(data: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav_file:
            frame_rate = wav_file.getframerate()
            if frame_rate <= 0:
                return None
            return round(wav_file.getnframes() / float(frame_rate), 2)
    except (wave.Error, EOFError, ValueError):
        return None


def validate_audio_upload(
    *,
    filename: str | None,
    data: bytes,
    max_audio_size_bytes: int,
    max_audio_duration_seconds: int = 120,
) -> ValidatedAudio:
    """Validate audio extension, size, actual byte signature, and WAV duration."""
    safe_name = _sanitize_audio_filename(filename)
    extension = PurePath(safe_name).suffix.lower()

    if extension not in ALLOWED_AUDIO_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_AUDIO_EXTENSIONS))
        raise BadRequestError(
            f"Unsupported audio format '{extension or 'unknown'}'. Allowed: {allowed}."
        )

    size_bytes = len(data)
    if size_bytes == 0:
        raise BadRequestError("Uploaded audio file is empty.")
    if size_bytes > max_audio_size_bytes:
        max_mb = max_audio_size_bytes / (1024 * 1024)
        raise PayloadTooLargeError(
            f"Audio exceeds the maximum allowed size of {max_mb:.0f} MB."
        )

    _verify_audio_signature(extension, data)

    duration_hint: float | None = None
    if extension == ".wav":
        duration_hint = _extract_wav_duration(data)
        if duration_hint is not None and duration_hint > max_audio_duration_seconds:
            raise BadRequestError(
                f"Audio duration ({duration_hint:.1f}s) exceeds maximum allowed "
                f"({max_audio_duration_seconds}s)."
            )

    return ValidatedAudio(
        filename=safe_name,
        extension=extension,
        content_type=_CANONICAL_AUDIO_MIME[extension],
        size_bytes=size_bytes,
        duration_hint=duration_hint,
        data=data,
    )


@contextmanager
def temp_audio_file(audio: ValidatedAudio) -> Iterator[Path]:
    """Write validated audio to a temp file and ALWAYS unlink it on exit/failure."""
    fd, raw_path = tempfile.mkstemp(prefix="documind_voice_", suffix=audio.extension)
    path = Path(raw_path)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(audio.data)
        yield path
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
