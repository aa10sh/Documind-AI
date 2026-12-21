"""Multilingual voice transcription (STT) package — English, Hindi, and Hinglish."""

from backend.documind.voice.audio_validator import (
    ValidatedAudio,
    temp_audio_file,
    validate_audio_upload,
)
from backend.documind.voice.base import STTProvider, STTResult
from backend.documind.voice.openai_stt import OpenAISTTProvider

__all__ = [
    "OpenAISTTProvider",
    "STTProvider",
    "STTResult",
    "ValidatedAudio",
    "temp_audio_file",
    "validate_audio_upload",
]
