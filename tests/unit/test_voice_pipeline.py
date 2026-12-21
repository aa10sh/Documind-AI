"""Unit tests for audio validation, temp cleanup, 3-way language detection, and OpenAI STT."""

import io
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from openai import APITimeoutError, RateLimitError

from backend.documind.ai.rag.language_detector import (
    classify_language_details,
    detect_language,
)
from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, LanguageCode, LanguageMode
from backend.documind.core.exceptions import (
    BadRequestError,
    ExternalServiceError,
    PayloadTooLargeError,
    QuotaExceededError,
)
from backend.documind.voice.audio_validator import (
    temp_audio_file,
    validate_audio_upload,
)
from backend.documind.voice.openai_stt import OpenAISTTProvider


def _make_wav_bytes(duration_seconds: float = 1.0, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\x00\x00" * int(sample_rate * duration_seconds))
    return buf.getvalue()


def test_three_way_language_classification_en_hi_and_hinglish():
    assert detect_language("How does gradient descent work in neural networks?") == LanguageCode.ENGLISH
    assert detect_language("मशीन लर्निंग क्या है?") == LanguageCode.HINDI
    assert detect_language("yeh kya hai batao") == LanguageCode.HINDI

    # Roman Hindi mixed with English technical vocabulary -> mixed_hi_en
    roman_mix = "Mujhe explain karo ki RAG architecture mein vector database ka role kya hota hai?"
    lang_r, meta_r = classify_language_details(roman_mix)
    assert lang_r == LanguageCode.MIXED_HI_EN
    assert meta_r["reason"] == "roman_hinglish_code_switch"

    # Devanagari Hindi mixed with English technical vocabulary -> mixed_hi_en
    dev_mix = "RAG architecture में vector database का role क्या होता है?"
    lang_d, meta_d = classify_language_details(dev_mix)
    assert lang_d == LanguageCode.MIXED_HI_EN
    assert meta_d["reason"] == "devanagari_and_english_mixed"

    # Explicit override respected
    assert (
        detect_language("Explain FAISS", requested_mode=LanguageMode.MIXED_HI_EN)
        == LanguageCode.MIXED_HI_EN
    )


def test_audio_validator_signatures_size_duration_and_temp_cleanup():
    wav_data = _make_wav_bytes(duration_seconds=2.5)
    validated = validate_audio_upload(
        filename="../../voice_note.wav",
        data=wav_data,
        max_audio_size_bytes=10 * 1024 * 1024,
        max_audio_duration_seconds=120,
    )
    assert validated.filename == "voice_note.wav"
    assert validated.content_type == "audio/wav"
    assert validated.duration_hint == 2.5

    # Other valid audio container signatures
    assert validate_audio_upload(filename="a.webm", data=b"\x1a\x45\xdf\xa3" + b"0" * 16, max_audio_size_bytes=1024).extension == ".webm"
    assert validate_audio_upload(filename="a.mp3", data=b"ID3" + b"0" * 16, max_audio_size_bytes=1024).extension == ".mp3"
    assert validate_audio_upload(filename="a.mp3", data=b"\xff\xfb" + b"0" * 16, max_audio_size_bytes=1024).extension == ".mp3"
    assert validate_audio_upload(filename="a.ogg", data=b"OggS" + b"0" * 16, max_audio_size_bytes=1024).extension == ".ogg"
    assert validate_audio_upload(filename="a.m4a", data=b"\x00\x00\x00\x18ftypM4A " + b"0" * 16, max_audio_size_bytes=1024).extension == ".m4a"

    # Invalid signatures, unsupported format, empty, oversize, over-duration
    with pytest.raises(BadRequestError, match="WAV signature"):
        validate_audio_upload(filename="spoof.wav", data=b"not-a-wav-file", max_audio_size_bytes=1024)
    with pytest.raises(BadRequestError, match="WebM signature"):
        validate_audio_upload(filename="spoof.webm", data=b"fake-webm-bytes", max_audio_size_bytes=1024)
    with pytest.raises(BadRequestError, match="Unsupported audio format"):
        validate_audio_upload(filename="bad.exe", data=b"MZ" + b"0" * 16, max_audio_size_bytes=1024)
    with pytest.raises(BadRequestError, match="empty"):
        validate_audio_upload(filename="empty.wav", data=b"", max_audio_size_bytes=1024)
    with pytest.raises(PayloadTooLargeError):
        validate_audio_upload(filename="big.wav", data=wav_data, max_audio_size_bytes=100)
    with pytest.raises(BadRequestError, match="duration"):
        validate_audio_upload(
            filename="long.wav",
            data=_make_wav_bytes(duration_seconds=10.0),
            max_audio_size_bytes=10 * 1024 * 1024,
            max_audio_duration_seconds=5,
        )

    # Temp file ALWAYS cleaned up on normal exit AND exception
    created_path: Path | None = None
    with temp_audio_file(validated) as p:
        created_path = p
        assert p.is_file()
    assert created_path is not None and not created_path.exists()

    err_path: Path | None = None
    with pytest.raises(RuntimeError, match="boom"), temp_audio_file(validated) as p:
        err_path = p
        assert p.is_file()
        raise RuntimeError("boom")
    assert err_path is not None and not err_path.exists()


def test_openai_stt_provider_models_hint_and_error_mapping(tmp_path: Path):
    audio_path = tmp_path / "clip.wav"
    audio_path.write_bytes(_make_wav_bytes(1.0))

    # gpt-4o-mini-transcribe uses json format and omits language for auto/mixed mode
    mock_client = MagicMock()
    mock_client.audio.transcriptions.create.return_value = SimpleNamespace(
        text="Mujhe explain karo ki RAG architecture mein FAISS ka role kya hai?"
    )
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        openai_api_key="sk-secret-never-leak",
        openai_stt_model="gpt-4o-mini-transcribe",
    )
    provider = OpenAISTTProvider(settings, client=mock_client)
    res = provider.transcribe(audio_path=audio_path, content_type="audio/wav", language_hint=None)
    assert "RAG" in res.transcript and "FAISS" in res.transcript
    call_kwargs = mock_client.audio.transcriptions.create.call_args.kwargs
    assert call_kwargs["model"] == "gpt-4o-mini-transcribe"
    assert call_kwargs["response_format"] == "json"
    assert "language" not in call_kwargs

    # whisper-1 uses verbose_json and returns duration/language metadata
    mock_client.audio.transcriptions.create.return_value = SimpleNamespace(
        text="What is machine learning?",
        language="english",
        duration=2.3,
    )
    w_settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        openai_api_key="sk-secret-never-leak",
        openai_stt_model="whisper-1",
    )
    w_res = OpenAISTTProvider(w_settings, client=mock_client).transcribe(
        audio_path=audio_path,
        content_type="audio/wav",
        language_hint="en",
    )
    assert w_res.duration_seconds == 2.3
    assert w_res.provider_language == "english"
    assert mock_client.audio.transcriptions.create.call_args.kwargs["response_format"] == "verbose_json"
    assert mock_client.audio.transcriptions.create.call_args.kwargs["language"] == "en"

    # Timeout -> ExternalServiceError (no secret leaked)
    req = httpx.Request("POST", "https://api.openai.com/v1/audio/transcriptions")
    mock_client.audio.transcriptions.create.side_effect = APITimeoutError(request=req)
    with pytest.raises(ExternalServiceError) as exc_info:
        provider.transcribe(audio_path=audio_path, content_type="audio/wav")
    assert "sk-secret-never-leak" not in exc_info.value.message

    # Rate limit -> QuotaExceededError
    resp = httpx.Response(429, request=req)
    mock_client.audio.transcriptions.create.side_effect = RateLimitError(
        "rate limited", response=resp, body=None
    )
    with pytest.raises(QuotaExceededError):
        provider.transcribe(audio_path=audio_path, content_type="audio/wav")
