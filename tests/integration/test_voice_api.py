"""Integration tests for Module 7 /api/v1/voice/transcribe and Hinglish RAG flow."""

import io
import json
import uuid
import wave
from collections.abc import Iterator, Sequence
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage

from backend.documind.ai.providers.embedding_provider import EmbeddingProvider
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment
from backend.documind.core.exceptions import ExternalServiceError
from backend.documind.db.base import Base
from backend.documind.db.session import create_db_engine, create_session_factory, get_db
from backend.documind.main import create_app
from backend.documind.storage import LocalFileStorage
from backend.documind.voice.base import STTProvider, STTResult

ORIGIN = "http://localhost:5173"


def _make_wav_bytes(duration_seconds: float = 1.2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(8000)
        wav_file.writeframes(b"\x00\x00" * int(8000 * duration_seconds))
    return buf.getvalue()


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    current_event: str | None = None
    for line in raw_text.splitlines():
        if line.startswith("event: "):
            current_event = line[len("event: ") :].strip()
        elif line.startswith("data: ") and current_event:
            events.append((current_event, json.loads(line[len("data: ") :])))
            current_event = None
    return events


class _FakeSTT(STTProvider):
    def __init__(self) -> None:
        self.next_transcript: str = "What is RAG architecture?"
        self.should_fail: bool = False
        self.seen_paths: list[Path] = []
        self.seen_hints: list[str | None] = []

    @property
    def model_name(self) -> str:
        return "gpt-4o-mini-transcribe"

    def transcribe(
        self,
        *,
        audio_path: Path,
        content_type: str,
        language_hint: str | None = None,
        prompt_hint: str | None = None,
    ) -> STTResult:
        self.seen_paths.append(audio_path)
        self.seen_hints.append(language_hint)
        assert audio_path.is_file()
        if self.should_fail:
            raise ExternalServiceError("Voice transcription timed out.")
        return STTResult(
            transcript=self.next_transcript,
            model=self.model_name,
        )


class _FakeChatLLM(LLMProvider):
    @property
    def model_name(self) -> str:
        return "gpt-4o-mini"

    @property
    def max_output_tokens(self) -> int:
        return 600

    def generate(self, messages: Sequence[BaseMessage], *, max_output_tokens: int | None = None) -> str:
        prompt = "\n".join(str(m.content) for m in messages)
        if "Hindi (or Hinglish) user query" in prompt:
            return "What is the role of a vector database in RAG architecture?"
        if "Translate the following English response into clear, natural Hindi" in prompt:
            return "RAG architecture में vector database relevant chunks खोजता है [rag.pdf, p. 1]।"
        return "In RAG architecture, a vector database retrieves relevant chunks [rag.pdf, p. 1]."

    def stream(self, messages: Sequence[BaseMessage], *, max_output_tokens: int | None = None) -> Iterator[str]:
        yield self.generate(messages, max_output_tokens=max_output_tokens)


class _FakeEmbedder(EmbeddingProvider):
    @property
    def model_name(self) -> str:
        return "text-embedding-3-small"

    @property
    def dimensions(self) -> int:
        return 1536

    def embed_query(self, text: str) -> list[float]:
        vec = [0.0] * 1536
        vec[0] = 1.0
        return vec

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]


@pytest.fixture
def voice_env(tmp_path):
    db_file = tmp_path / "voice_test.db"
    storage_dir = tmp_path / "uploads"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        public_base_url=ORIGIN,
        cookie_secure=False,
        database_url=f"sqlite:///{db_file.as_posix()}",
        local_storage_dir=storage_dir,
        enable_ocr=False,
        min_similarity_score=0.1,
        voice_rate_limit_attempts=5,
        voice_rate_limit_window_seconds=60,
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    app = create_app(settings)
    stt = _FakeSTT()
    storage = LocalFileStorage(storage_dir)
    app.state.stt_provider = stt
    app.state.storage_provider = storage
    app.state.llm_provider = _FakeChatLLM()
    app.state.embedding_provider = _FakeEmbedder()

    def _override_get_db():
        db = SessionLocal()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as client:
        yield client, settings, stt, storage
    engine.dispose()


def _register_headers(client: TestClient, settings: Settings, email: str):
    client.cookies.clear()
    res = client.post(
        "/api/v1/auth/register",
        headers={"Origin": ORIGIN},
        json={"email": email, "password": "ValidPass123!"},
    )
    assert res.status_code == 201
    cookie_val = client.cookies.get(settings.cookie_name)
    csrf = res.json()["csrf_token"]
    headers = {
        "Origin": ORIGIN,
        settings.csrf_header_name: csrf,
        "Cookie": f"{settings.cookie_name}={cookie_val}",
    }
    client.cookies.clear()
    return headers


def test_voice_transcribe_security_cleanup_all_modes_and_chat_integration(voice_env):
    client, settings, stt, storage = voice_env
    headers_a = _register_headers(client, settings, "va@example.com")
    wav_data = _make_wav_bytes(1.2)

    # Unauthenticated -> 401
    assert (
        client.post(
            "/api/v1/voice/transcribe",
            files={"file": ("q.wav", wav_data, "audio/wav")},
        ).status_code
        == 401
    )

    # Bad CSRF -> 403
    assert (
        client.post(
            "/api/v1/voice/transcribe",
            headers={"Origin": ORIGIN, "Cookie": headers_a["Cookie"], settings.csrf_header_name: "bad"},
            files={"file": ("q.wav", wav_data, "audio/wav")},
        ).status_code
        == 403
    )

    # 1. Roman Hinglish transcript preserves code-switching & technical terms
    stt.next_transcript = "Mujhe explain karo ki RAG architecture mein vector database ka role kya hota hai?"
    r_hinglish = client.post(
        "/api/v1/voice/transcribe",
        headers=headers_a,
        files={"file": ("q.wav", wav_data, "audio/wav")},
    )
    assert r_hinglish.status_code == 200
    body = r_hinglish.json()
    assert body["transcript"] == stt.next_transcript
    assert body["detected_language"] == "mixed_hi_en"
    assert body["duration_hint"] == 1.2
    assert body["editable"] is True
    assert stt.seen_hints[-1] is None  # did not force HI or EN in auto mode
    assert not stt.seen_paths[-1].exists()  # temp audio cleaned up!

    # Confirm STT did NOT auto-create any thread/message or permanently store raw audio
    assert client.get("/api/v1/threads", headers=headers_a).json()["threads"] == []
    assert [p for p in storage.base_dir.rglob("*") if p.is_file()] == []

    # 2. Pure English transcript
    stt.next_transcript = "How does RAG architecture work?"
    r_en = client.post(
        "/api/v1/voice/transcribe",
        headers=headers_a,
        files={"file": ("en.wav", wav_data, "audio/wav")},
    )
    assert r_en.status_code == 200 and r_en.json()["detected_language"] == "en"

    # 3. Devanagari Hindi mixed with English terms
    stt.next_transcript = "RAG architecture में vector database का role क्या होता है?"
    r_dev = client.post(
        "/api/v1/voice/transcribe",
        headers=headers_a,
        files={"file": ("hi.wav", wav_data, "audio/wav")},
    )
    assert r_dev.status_code == 200 and r_dev.json()["detected_language"] == "mixed_hi_en"

    # 4. Empty transcription -> 400
    stt.next_transcript = "   "
    r_empty = client.post(
        "/api/v1/voice/transcribe",
        headers=headers_a,
        files={"file": ("silent.wav", wav_data, "audio/wav")},
    )
    assert r_empty.status_code == 400

    # 5. Provider failure -> 502 AND temp file still deleted!
    stt.should_fail = True
    r_fail = client.post(
        "/api/v1/voice/transcribe",
        headers=headers_a,
        files={"file": ("fail.wav", wav_data, "audio/wav")},
    )
    assert r_fail.status_code == 502
    assert not stt.seen_paths[-1].exists()
    stt.should_fail = False

    # 6. Rate limit (6th call within window returns 429 + Retry-After)
    stt.next_transcript = "Quick question?"
    r_limited = client.post(
        "/api/v1/voice/transcribe",
        headers=headers_a,
        files={"file": ("q6.wav", wav_data, "audio/wav")},
    )
    assert r_limited.status_code == 429
    assert "retry-after" in {k.lower() for k in r_limited.headers}

    # 7. Integrate edited mixed_hi_en voice transcript into Module 6 SSE chat workflow
    up = client.post(
        "/api/v1/documents?process_now=true",
        headers=headers_a,
        files={"file": ("rag.pdf", _make_pdf_bytes("RAG architecture uses vector database."), "application/pdf")},
    )
    assert up.status_code == 201
    tid = client.post("/api/v1/threads", headers=headers_a, json={"title": "Voice Chat"}).json()["id"]

    edited_query = "Mujhe explain karo ki RAG architecture mein vector database ka role kya hota hai?"
    sse = client.post(
        f"/api/v1/threads/{tid}/messages/stream",
        headers=headers_a,
        json={
            "question": edited_query,
            "input_type": "voice",
            "client_request_id": "voice-turn-1",
        },
    )
    assert sse.status_code == 200
    events = _parse_sse(sse.text)
    stages = [d["stage"] for e, d in events if e == "progress"]
    assert "translating_query" in stages
    assert "translating_response" in stages
    completed = next(d for e, d in events if e == "completed")
    assert completed["detected_language"] == "mixed_hi_en"
    assert "[rag.pdf, p. 1]" in completed["answer"]

    # Verify input_type="voice" persisted in canonical messages
    msgs = client.get(f"/api/v1/threads/{tid}/messages", headers=headers_a).json()["messages"]
    assert msgs[0]["input_type"] == "voice"
    assert uuid.UUID(msgs[1]["id"])
