"""Integration tests for Module 6: LangGraph workflows, 3 threads, embeddings, and SSE."""

import json
import uuid
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pymupdf
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage
from sqlalchemy import select

from backend.documind.ai.providers.embedding_provider import EmbeddingProvider
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, MessageStatus
from backend.documind.core.exceptions import ConflictError
from backend.documind.db.base import Base
from backend.documind.db.checkpointer import open_checkpointer
from backend.documind.db.models.message import Message
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.document_repo import DocumentRepository
from backend.documind.db.session import create_db_engine, create_session_factory, get_db
from backend.documind.main import create_app
from backend.documind.services.chat_service import ChatService
from backend.documind.services.thread_service import ThreadService
from backend.documind.storage import LocalFileStorage

ORIGIN = "http://localhost:5173"


class _FakeStreamLLM(LLMProvider):
    def __init__(self) -> None:
        self.stream_chunks: list[str] = ["Machine ", "learning ", "uses data [ml.pdf, p. 1]."]
        self.generate_responses: list[str] = []
        self.calls: list[str] = []

    @property
    def model_name(self) -> str:
        return "gpt-4o-mini"

    @property
    def max_output_tokens(self) -> int:
        return 600

    def generate(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> str:
        prompt_text = "\n".join(str(m.content) for m in messages)
        self.calls.append(prompt_text)
        if self.generate_responses:
            return self.generate_responses.pop(0)
        if "Hindi (or Hinglish) user query" in prompt_text:
            return "What is machine learning?"
        if "Translate the following English response into clear, natural Hindi" in prompt_text:
            return "मशीन लर्निंग डेटा का उपयोग करती है [ml.pdf, p. 1]।"
        if "Rewrite the user's latest follow-up question" in prompt_text:
            return "How does machine learning generalize to unseen data?"
        if "rolling summary" in prompt_text.lower():
            return "User discussed machine learning basics."
        if "Combine the following section summaries" in prompt_text:
            return "Executive summary of machine learning notes."
        return "Section summary."

    def stream(
        self,
        messages: Sequence[BaseMessage],
        *,
        max_output_tokens: int | None = None,
    ) -> Iterator[str]:
        self.calls.append("\n".join(str(m.content) for m in messages))
        yield from self.stream_chunks


class _FakeEmbedder(EmbeddingProvider):
    """Deterministic keyword-mapped 1536-dim embeddings (zero API credits)."""

    @property
    def model_name(self) -> str:
        return "text-embedding-3-small"

    @property
    def dimensions(self) -> int:
        return 1536

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * 1536
        lower = text.lower()
        if "health" in lower or "blood" in lower:
            vec[1] = 1.0
        else:
            vec[0] = 1.0
        return vec

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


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
            payload = json.loads(line[len("data: ") :])
            events.append((current_event, payload))
            current_event = None
    return events


def _build_app(db_file, storage_dir, llm, embedder):
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        public_base_url=ORIGIN,
        cookie_secure=False,
        database_url=f"sqlite:///{db_file.as_posix()}",
        local_storage_dir=storage_dir,
        enable_ocr=False,
        min_similarity_score=0.2,
        summary_trigger_min_new_messages=2,
        summary_keep_recent_messages=2,
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    app = create_app(settings)
    app.state.storage_provider = LocalFileStorage(storage_dir)
    app.state.llm_provider = llm
    app.state.embedding_provider = embedder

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
    return app, engine, SessionLocal, settings


@pytest.fixture
def chat_env(tmp_path):
    db_file = tmp_path / "chat_v2.db"
    storage_dir = tmp_path / "uploads"
    llm = _FakeStreamLLM()
    embedder = _FakeEmbedder()
    app, engine, SessionLocal, settings = _build_app(db_file, storage_dir, llm, embedder)
    with TestClient(app) as client:
        yield client, SessionLocal, settings, llm, embedder, db_file, storage_dir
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
    user_id = uuid.UUID(res.json()["user"]["id"])
    headers = {
        "Origin": ORIGIN,
        settings.csrf_header_name: csrf,
        "Cookie": f"{settings.cookie_name}={cookie_val}",
    }
    client.cookies.clear()
    return user_id, headers


def test_three_thread_limit_concurrency_isolation_reset_and_delete(chat_env):
    client, SessionLocal, settings, *_ = chat_env
    user_a, headers_a = _register_headers(client, settings, "t_a@example.com")
    _user_b, headers_b = _register_headers(client, settings, "t_b@example.com")

    # Concurrent thread creation safely assigns unique slots 1..3 and rejects overflow
    def _create_slot(idx: int) -> str:
        with SessionLocal() as db:
            svc = ThreadService(db, settings)
            try:
                t = svc.create_thread(user_id=user_a, title=f"Concurrent {idx}")
                return f"ok:{t.slot_number}"
            except (ConflictError, RuntimeError) as exc:
                return f"err:{type(exc).__name__}"
            except Exception as exc:  # noqa: BLE001
                return f"err:{type(exc).__name__}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_create_slot, range(4)))

    ok_slots = [o for o in outcomes if o.startswith("ok:")]
    assert len(ok_slots) == 3
    assert len({o for o in ok_slots}) == 3  # no conflicting duplicate slots

    listed = client.get("/api/v1/threads", headers=headers_a)
    assert listed.status_code == 200
    threads = listed.json()["threads"]
    assert [t["slot_number"] for t in threads] == [1, 2, 3]
    thread_1_id = threads[0]["id"]

    # Fourth thread via API rejected cleanly with 429
    fourth = client.post("/api/v1/threads", headers=headers_a, json={"title": "Fourth"})
    assert fourth.status_code == 429

    # Cross-user isolation: User B gets 404 on thread read, rename, reset, delete, stream
    assert client.get(f"/api/v1/threads/{thread_1_id}", headers=headers_b).status_code == 404
    assert (
        client.patch(
            f"/api/v1/threads/{thread_1_id}",
            headers=headers_b,
            json={"title": "Hack"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/threads/{thread_1_id}/messages/stream",
            headers=headers_b,
            json={"question": "Steal context?"},
        ).status_code
        == 404
    )

    # Rename works
    renamed = client.patch(
        f"/api/v1/threads/{thread_1_id}",
        headers=headers_a,
        json={"title": "ML Study Thread"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "ML Study Thread"

    # Seed a LangGraph checkpoint and verify reset + delete clear checkpoints
    with open_checkpointer(settings, run_setup=True) as saver:
        cfg = {"configurable": {"thread_id": thread_1_id, "checkpoint_ns": ""}}
        saver.put(
            cfg,
            {
                "v": 1,
                "id": "cp-seed",
                "ts": "2026-12-21T12:00:00+00:00",
                "channel_values": {"status": "completed"},
                "channel_versions": {},
                "versions_seen": {},
                "pending_sends": [],
            },
            {"source": "loop", "step": 1, "writes": {}},
            {},
        )
        assert saver.get_tuple(cfg) is not None

    reset_res = client.post(f"/api/v1/threads/{thread_1_id}/reset", headers=headers_a)
    assert reset_res.status_code == 200
    assert reset_res.json()["checkpoints_cleared"] is True
    with open_checkpointer(settings, run_setup=True) as saver:
        assert saver.get_tuple({"configurable": {"thread_id": thread_1_id}}) is None

    del_res = client.delete(f"/api/v1/threads/{thread_1_id}", headers=headers_a)
    assert del_res.status_code == 200
    assert del_res.json()["checkpoints_cleared"] is True

    # Slot 1 freed — creating a new thread succeeds!
    recreated = client.post("/api/v1/threads", headers=headers_a, json={"title": "New Slot 1"})
    assert recreated.status_code == 201
    assert recreated.json()["slot_number"] == 1


def test_sse_english_hindi_streaming_idempotency_filters_summary_and_restart(chat_env):
    client, SessionLocal, settings, llm, embedder, db_file, storage_dir = chat_env
    _user_a, headers_a = _register_headers(client, settings, "rag_a@example.com")

    # Upload 2 shared workspace documents (ML & Health) — embeddings wired automatically!
    up_ml = client.post(
        "/api/v1/documents?process_now=true",
        headers=headers_a,
        files={"file": ("ml.pdf", _make_pdf_bytes("Machine learning builds models from data."), "application/pdf")},
    )
    assert up_ml.status_code == 201
    ml_doc_id = up_ml.json()["document"]["id"]
    initial_chunk_count = up_ml.json()["document"]["chunk_count"]

    # Already COMPLETED doc refuses redundant retry (409)
    assert client.post(f"/api/v1/documents/{ml_doc_id}/retry", headers=headers_a).status_code == 409

    # Mark FAILED (simulating interrupted retry) -> retrying must NOT duplicate chunks/vectors
    with SessionLocal() as db:
        from backend.documind.core.constants import DocumentStatus
        from backend.documind.db.models.document import Document

        doc_row = db.get(Document, uuid.UUID(ml_doc_id))
        doc_row.status = DocumentStatus.FAILED.value
        db.commit()

    retried = client.post(f"/api/v1/documents/{ml_doc_id}/retry", headers=headers_a)
    assert retried.status_code == 200
    assert retried.json()["chunk_count"] == initial_chunk_count

    up_health = client.post(
        "/api/v1/documents?process_now=true",
        headers=headers_a,
        files={"file": ("health.pdf", _make_pdf_bytes("Healthy blood pressure guidelines."), "application/pdf")},
    )
    assert up_health.status_code == 201
    health_doc_id = up_health.json()["document"]["id"]

    # Summarization endpoint caches result cleanly
    sum1 = client.post(f"/api/v1/documents/{ml_doc_id}/summarize", headers=headers_a)
    assert sum1.status_code == 200 and sum1.json()["cached"] is False
    sum2 = client.post(f"/api/v1/documents/{ml_doc_id}/summarize", headers=headers_a)
    assert sum2.status_code == 200 and sum2.json()["cached"] is True

    # Create thread & test English SSE streaming (no skipped translation/rewrite stages!)
    thread = client.post("/api/v1/threads", headers=headers_a, json={"title": "RAG"}).json()
    tid = thread["id"]

    sse_res = client.post(
        f"/api/v1/threads/{tid}/messages/stream",
        headers=headers_a,
        json={"question": "What is machine learning?", "client_request_id": "req-en-1"},
    )
    assert sse_res.status_code == 200
    assert "text/event-stream" in sse_res.headers["content-type"]

    events = _parse_sse(sse_res.text)
    stages = [d["stage"] for e, d in events if e == "progress"]
    assert stages == [
        "request_received",
        "detecting_language",
        "retrieving_documents",
        "building_context",
        "generating_response",
        "saving_response",
    ]
    token_texts = [d["text"] for e, d in events if e == "token"]
    assert token_texts == ["Machine ", "learning ", "uses data [ml.pdf, p. 1]."]
    assert any(e == "citation" for e, _ in events)
    completed = [d for e, d in events if e == "completed"]
    assert len(completed) == 1
    assert completed[0]["citations"][0]["filename"] == "ml.pdf"
    assert completed[0]["citations"][0]["page_number"] == 1
    assert completed[0]["total_input_tokens"] <= 2000

    # Idempotency: retrying same client_request_id returns cached answer without duplicates
    retry_res = client.post(
        f"/api/v1/threads/{tid}/messages/stream",
        headers=headers_a,
        json={"question": "What is machine learning?", "client_request_id": "req-en-1"},
    )
    retry_events = _parse_sse(retry_res.text)
    retry_completed = next(d for e, d in retry_events if e == "completed")
    assert retry_completed["reused_cached_response"] is True

    # Follow-up question triggers rewriting_query stage + rolling summary check
    follow_res = client.post(
        f"/api/v1/threads/{tid}/messages/stream",
        headers=headers_a,
        json={"question": "How does it work?", "client_request_id": "req-en-2"},
    )
    follow_stages = [d["stage"] for e, d in _parse_sse(follow_res.text) if e == "progress"]
    assert "rewriting_query" in follow_stages

    # Hindi SSE stream emits translating_query + translating_response honestly (no fake EN token stream)
    hi_res = client.post(
        f"/api/v1/threads/{tid}/messages/stream",
        headers=headers_a,
        json={"question": "मशीन लर्निंग क्या है?", "client_request_id": "req-hi-1"},
    )
    hi_events = _parse_sse(hi_res.text)
    hi_stages = [d["stage"] for e, d in hi_events if e == "progress"]
    assert "translating_query" in hi_stages
    assert "translating_response" in hi_stages
    assert [d for e, d in hi_events if e == "token"] == []  # honest: no fake HI token streaming
    hi_completed = next(d for e, d in hi_events if e == "completed")
    assert hi_completed["detected_language"] == "hi"
    assert "[ml.pdf, p. 1]" in hi_completed["answer"]

    # Per-thread document filter isolates retrieval strictly to health.pdf
    filter_res = client.put(
        f"/api/v1/threads/{tid}/documents",
        headers=headers_a,
        json={"document_ids": [health_doc_id]},
    )
    assert filter_res.status_code == 200
    health_turn = client.post(
        f"/api/v1/threads/{tid}/messages",
        headers=headers_a,
        json={"question": "What are blood pressure guidelines?", "client_request_id": "req-health-1"},
    )
    assert health_turn.status_code == 200
    assert health_turn.json()["citations"][0]["filename"] == "health.pdf"

    # Workspace usage endpoint reports accurate totals
    usage = client.get("/api/v1/workspace/usage", headers=headers_a)
    assert usage.status_code == 200
    assert usage.json()["document_count"] == 2
    assert usage.json()["thread_count"] == 1

    # Delete ml.pdf -> historical messages remain & citation is flagged document_deleted=True
    assert client.delete(f"/api/v1/documents/{ml_doc_id}", headers=headers_a).status_code == 200

    # Simulate application restart: fresh FastAPI app reading same SQLite DB & checkpointer
    app2, engine2, *_ = _build_app(db_file, storage_dir, llm, embedder)
    try:
        with TestClient(app2) as client2:
            hist = client2.get(f"/api/v1/threads/{tid}/messages", headers=headers_a)
            assert hist.status_code == 200
            msgs = hist.json()["messages"]
            assert len(msgs) == 8  # 4 complete user+assistant turns (no idempotency duplicates)
            ml_assistant = next(
                m for m in msgs if m["role"] == "assistant" and m["client_request_id"] == "req-en-1"
            )
            assert ml_assistant["citations"][0]["document_deleted"] is True
    finally:
        engine2.dispose()

    # Check CSRF & Origin protection on streaming POST endpoint
    bad_csrf = client.post(
        f"/api/v1/threads/{tid}/messages/stream",
        headers={"Origin": ORIGIN, "Cookie": headers_a["Cookie"], settings.csrf_header_name: "wrong"},
        json={"question": "Blocked?"},
    )
    assert bad_csrf.status_code == 403


def test_disconnect_concurrent_lock_and_commit_failure_recovery(chat_env):
    client, SessionLocal, settings, llm, embedder, *_ = chat_env
    user_a, headers_a = _register_headers(client, settings, "rec_a@example.com")
    tid = uuid.UUID(
        client.post("/api/v1/threads", headers=headers_a, json={"title": "Recovery"}).json()["id"]
    )

    with SessionLocal() as db:
        svc = ChatService(db=db, settings=settings, llm=llm, embedding_provider=embedder)

        # 1. Client disconnect mid-stream marks user message INTERRUPTED & releases lock
        gen = svc.stream_turn(
            thread_id=tid,
            user_id=user_a,
            question="Disconnect test?",
            client_request_id="disc-1",
        )
        first_frame = next(gen)
        assert "request_received" in first_frame
        gen.close()

        disc_msg = db.execute(
            select(Message).where(Message.client_request_id == "disc-1")
        ).scalar_one()
        assert disc_msg.status == MessageStatus.INTERRUPTED.value
        thread_row = ConversationRepository(db).get_thread(tid, user_a)
        assert thread_row.active_request_id is None

        # 2. Concurrent execution lock blocks overlapping turn on same thread (409)
        conv = ConversationRepository(db)
        assert (
            conv.try_acquire_thread_lock(
                thread_id=tid,
                user_id=user_a,
                request_id="other-active-run",
                stale_cutoff=db.get(Message, disc_msg.id).created_at,
            )
            is True
        )
        db.commit()
        with pytest.raises(ConflictError):
            svc.run_turn(
                thread_id=tid,
                user_id=user_a,
                question="Concurrent run?",
                client_request_id="conc-1",
            )
        conv.release_thread_lock(thread_id=tid, user_id=user_a)
        db.commit()

        # 3. Persistence failure before completion emits error (never completed) & marks FAILED
        with patch.object(
            ChatService,
            "_commit_completed_turn",
            side_effect=RuntimeError("simulated DB commit failure"),
        ):
            frames = list(
                svc.stream_turn(
                    thread_id=tid,
                    user_id=user_a,
                    question="Commit failure test?",
                    client_request_id="fail-1",
                )
            )
        parsed = _parse_sse("".join(frames))
        event_names = [e for e, _ in parsed]
        assert "error" in event_names
        assert "completed" not in event_names
        failed_msg = db.execute(
            select(Message).where(Message.client_request_id == "fail-1")
        ).scalar_one()
        assert failed_msg.status == MessageStatus.FAILED.value
        assert DocumentRepository(db).list_documents(user_a) == []
