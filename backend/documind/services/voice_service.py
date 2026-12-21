"""Voice transcription orchestration service (temp-only audio, no auto-submit)."""

import uuid

from backend.documind.ai.rag.language_detector import classify_language_details
from backend.documind.core.config import Settings
from backend.documind.core.constants import LanguageMode
from backend.documind.core.exceptions import BadRequestError
from backend.documind.core.logging import logger
from backend.documind.core.security import LoginRateLimiter
from backend.documind.schemas.voice import VoiceTranscriptionResponse
from backend.documind.services.auth_service import RateLimitExceededError
from backend.documind.voice.audio_validator import (
    temp_audio_file,
    validate_audio_upload,
)
from backend.documind.voice.base import STTProvider


class VoiceService:
    """Validates audio, transcribes via temp file, and classifies en/hi/mixed_hi_en.

    Never stores raw audio permanently and never auto-submits a chat message.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        stt_provider: STTProvider,
        rate_limiter: LoginRateLimiter,
    ) -> None:
        self.settings = settings
        self.stt_provider = stt_provider
        self.rate_limiter = rate_limiter

    def transcribe_audio(
        self,
        *,
        user_id: uuid.UUID,
        filename: str | None,
        data: bytes,
        language_hint: LanguageMode = LanguageMode.AUTO,
    ) -> VoiceTranscriptionResponse:
        if not self.settings.enable_voice:
            raise BadRequestError("Voice transcription is currently disabled.")

        allowed, retry_after = self.rate_limiter.check_and_record(f"voice:{user_id}")
        if not allowed:
            logger.warning("Voice transcription rate limit exceeded")
            raise RateLimitExceededError(retry_after_seconds=retry_after)

        validated = validate_audio_upload(
            filename=filename,
            data=data,
            max_audio_size_bytes=self.settings.max_audio_size_bytes,
            max_audio_duration_seconds=self.settings.max_audio_duration_seconds,
        )

        # Only pass ISO language code when caller explicitly requested pure EN or HI.
        provider_lang_hint: str | None = (
            language_hint.value
            if language_hint in {LanguageMode.ENGLISH, LanguageMode.HINDI}
            else None
        )

        with temp_audio_file(validated) as tmp_path:
            stt_result = self.stt_provider.transcribe(
                audio_path=tmp_path,
                content_type=validated.content_type,
                language_hint=provider_lang_hint,
            )

        transcript = stt_result.transcript.strip()
        if not transcript:
            raise BadRequestError(
                "No usable speech was detected in the audio. Please try again."
            )

        detected_lang, meta = classify_language_details(
            transcript,
            requested_mode=language_hint,
        )
        if stt_result.provider_language:
            meta["provider_language"] = stt_result.provider_language
        if stt_result.confidence is not None:
            meta["provider_confidence"] = stt_result.confidence

        duration_hint = (
            stt_result.duration_seconds
            if stt_result.duration_seconds is not None
            else validated.duration_hint
        )

        logger.info(
            f"Voice transcribed (language={detected_lang.value}, "
            f"bytes={validated.size_bytes}, model={stt_result.model})"
        )
        return VoiceTranscriptionResponse(
            transcript=transcript,
            detected_language=detected_lang.value,
            duration_hint=duration_hint,
            detection_metadata=meta,
            model=stt_result.model,
            editable=True,
        )
