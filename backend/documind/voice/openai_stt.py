"""OpenAI Speech-to-Text adapter supporting gpt-4o-mini-transcribe and whisper-1.

Cost note: OpenAI transcription is a separate pay-as-you-go API expense (distinct
from Render/Supabase zero-cost hosting). Keep model configurable via Settings.
"""

from pathlib import Path

from openai import (
    APITimeoutError,
    OpenAI,
    OpenAIError,
    RateLimitError,
)

from backend.documind.core.config import Settings
from backend.documind.core.exceptions import (
    BadRequestError,
    ExternalServiceError,
    QuotaExceededError,
)
from backend.documind.core.logging import logger
from backend.documind.voice.base import STTProvider, STTResult

# Preserves code-switching and English technical terminology without forcing translation.
MULTILINGUAL_STT_PROMPT_HINT = (
    "Transcribe verbatim in the original spoken language or natural Hindi-English "
    "code-switching (Hinglish). Do not translate. For Hindi, prefer Devanagari script "
    "(देवनागरी लिपि), not Urdu/Perso-Arabic script. Preserve technical terms, acronyms "
    "(e.g., RAG, LLM, API, FAISS, SQL), product names, medical terms, and filenames."
)

# Devanagari seed text strongly anchors OpenAI transcription away from Urdu script.
HINDI_STT_PROMPT_HINT = (
    "यह हिंदी ऑडियो है। कृपया इसे केवल देवनागरी लिपि में लिखें, उर्दू या फ़ारसी लिपि में कभी नहीं। "
    "English technical terms, acronyms (RAG, LLM, API, SQL), names, and filenames verbatim रखें।"
)


class OpenAISTTProvider(STTProvider):
    """OpenAI transcription adapter reading credentials and model from Settings."""

    def __init__(self, settings: Settings, *, client: OpenAI | None = None) -> None:
        if client is None and not settings.openai_api_key:
            raise BadRequestError("OPENAI_API_KEY is not configured for voice transcription.")
        self._model_name = settings.openai_stt_model
        self._timeout = settings.stt_timeout_seconds
        self._client = client or OpenAI(
            api_key=settings.openai_api_key.get_secret_value(),  # type: ignore[union-attr]
            timeout=self._timeout,
        )

    @property
    def model_name(self) -> str:
        return self._model_name

    def _response_format(self) -> str:
        # whisper-1 supports verbose_json (returns duration & language metadata);
        # gpt-4o-mini-transcribe uses json cleanly.
        if self._model_name == "whisper-1":
            return "verbose_json"
        return "json"

    def transcribe(
        self,
        *,
        audio_path: Path,
        content_type: str,
        language_hint: str | None = None,
        prompt_hint: str | None = None,
    ) -> STTResult:
        default_prompt = (
            HINDI_STT_PROMPT_HINT if language_hint == "hi" else MULTILINGUAL_STT_PROMPT_HINT
        )
        kwargs: dict = {
            "model": self._model_name,
            "response_format": self._response_format(),
            "prompt": prompt_hint or default_prompt,
            "timeout": self._timeout,
        }
        # Only pass explicit ISO language when caller specifically requested pure EN or HI.
        if language_hint in {"en", "hi"}:
            kwargs["language"] = language_hint

        try:
            with audio_path.open("rb") as audio_file:
                response = self._client.audio.transcriptions.create(
                    file=audio_file,
                    **kwargs,
                )
        except APITimeoutError as exc:
            logger.error("OpenAI STT request timed out")
            raise ExternalServiceError(
                "Voice transcription timed out. Please try a shorter clip."
            ) from exc
        except RateLimitError as exc:
            logger.warning("OpenAI STT rate limit reached")
            raise QuotaExceededError(
                "Voice transcription service is temporarily busy. Please retry shortly."
            ) from exc
        except (OpenAIError, OSError, ValueError) as exc:
            logger.error(f"OpenAI STT failed: {type(exc).__name__}")
            raise ExternalServiceError(
                "Voice transcription service failed to process the audio."
            ) from exc

        text = getattr(response, "text", None) or ""
        provider_lang = getattr(response, "language", None)
        duration = getattr(response, "duration", None)

        return STTResult(
            transcript=str(text).strip(),
            model=self._model_name,
            provider_language=str(provider_lang) if provider_lang else None,
            duration_seconds=float(duration) if duration is not None else None,
        )
