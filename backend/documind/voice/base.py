"""Injectable Speech-to-Text (STT) provider interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class STTResult:
    """Raw transcription result from an STT provider prior to app classification."""

    transcript: str
    model: str
    provider_language: str | None = None
    duration_seconds: float | None = None
    confidence: float | None = None


class STTProvider(ABC):
    """Provider-independent contract for audio transcription."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Configured transcription model identifier."""

    @abstractmethod
    def transcribe(
        self,
        *,
        audio_path: Path,
        content_type: str,
        language_hint: str | None = None,
        prompt_hint: str | None = None,
    ) -> STTResult:
        """Transcribe a temporary audio file without persisting audio."""
