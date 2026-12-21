"""PostgreSQL + pgvector integration tests (requires TEST_POSTGRES_URL env var).

Run locally with Docker:
    docker compose -f docker-compose.v2.yml up -d postgres
    set TEST_POSTGRES_URL=postgresql+psycopg://documind:documind_dev@localhost:5432/documind
    .venv\\Scripts\\python.exe -m pytest tests/integration/test_pgvector_retrieval.py -v
"""

import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from backend.documind.core.config import BACKEND_DIR, Settings
from backend.documind.core.constants import (
    AppEnvironment,
    DocumentStatus,
    MessageStatus,
)
from backend.documind.db.checkpointer import (
    delete_thread_checkpoints,
    open_checkpointer,
)
from backend.documind.db.repositories import (
    AuthRepository,
    ConversationRepository,
    DocumentRepository,
    PgVectorRepository,
)
from backend.documind.db.session import create_db_engine, create_session_factory

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not TEST_POSTGRES_URL,
    reason=(
        "TEST_POSTGRES_URL not set; PostgreSQL/pgvector integration tests skipped "
        "(start Docker Desktop + docker-compose.v2.yml to execute)."
    ),
)


def _unit_vec(idx: int, dims: int = 1536) -> list[float]:
    vec = [0.0] * dims
    vec[idx] = 1.0
    return vec


def test_alembic_pgvector_isolation_concurrency_idempotency_and_checkpoints():
    assert TEST_POSTGRES_URL is not None
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_POSTGRES_URL)

    # 1. Clean migration round-trip on real PostgreSQL + pgvector
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        database_url=TEST_POSTGRES_URL,
    )
    engine = create_db_engine(settings)
    SessionLocal = create_session_factory(engine)
    db = SessionLocal()
    try:
        auth = AuthRepository(db)
        docs = DocumentRepository(db)
        conv = ConversationRepository(db)
        vectors = PgVectorRepository(db)

        user_a = auth.create_user(email="pg_a@example.com", password_hash="h")
        user_b = auth.create_user(email="pg_b@example.com", password_hash="h")

        # 2. Vector insert, similarity threshold, user & document isolation
        doc_a1 = docs.create_document(
            user_id=user_a.id,
            original_filename="pg_ml.pdf",
            storage_key=f"users/{user_a.id}/pg_ml.pdf",
            content_type="application/pdf",
            file_size_bytes=100,
            sha256_hash="1" * 64,
            status=DocumentStatus.UPLOADED.value,
        )
        doc_a2 = docs.create_document(
            user_id=user_a.id,
            original_filename="pg_other.pdf",
            storage_key=f"users/{user_a.id}/pg_other.pdf",
            content_type="application/pdf",
            file_size_bytes=100,
            sha256_hash="2" * 64,
            status=DocumentStatus.COMPLETED.value,
        )
        doc_b = docs.create_document(
            user_id=user_b.id,
            original_filename="pg_secret.pdf",
            storage_key=f"users/{user_b.id}/pg_secret.pdf",
            content_type="application/pdf",
            file_size_bytes=100,
            sha256_hash="3" * 64,
            status=DocumentStatus.COMPLETED.value,
        )
        doc_b_queued = docs.create_document(
            user_id=user_b.id,
            original_filename="pg_queued.pdf",
            storage_key=f"users/{user_b.id}/pg_queued.pdf",
            content_type="application/pdf",
            file_size_bytes=100,
            sha256_hash="4" * 64,
            status=DocumentStatus.UPLOADED.value,
        )
        db.commit()

        # 3. Cross-process advisory lock job claim: global limit (1) takes precedence
        claimed_1, r1 = docs.try_claim_processing_job(
            document_id=doc_a1.id,
            user_id=user_a.id,
            max_global_jobs=1,
            max_user_jobs=2,
        )
        assert claimed_1 is True and r1 == "claimed"
        db.commit()

        claimed_2, r2 = docs.try_claim_processing_job(
            document_id=doc_b_queued.id,
            user_id=user_b.id,
            max_global_jobs=1,
            max_user_jobs=2,
        )
        assert claimed_2 is False and r2 == "global_busy"

        docs.update_status(doc_a1, status=DocumentStatus.COMPLETED.value)
        c_a1 = docs.replace_chunks(
            document_id=doc_a1.id,
            user_id=user_a.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "PG A1", "token_count": 2}],
        )[0]
        c_a2 = docs.replace_chunks(
            document_id=doc_a2.id,
            user_id=user_a.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "PG A2", "token_count": 2}],
        )[0]
        c_b = docs.replace_chunks(
            document_id=doc_b.id,
            user_id=user_b.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "PG B", "token_count": 2}],
        )[0]

        vectors.upsert_embeddings(
            user_id=user_a.id,
            document_id=doc_a1.id,
            chunk_embeddings=[(c_a1.id, _unit_vec(0))],
        )
        vectors.upsert_embeddings(
            user_id=user_a.id,
            document_id=doc_a2.id,
            chunk_embeddings=[(c_a2.id, _unit_vec(1))],
        )
        vectors.upsert_embeddings(
            user_id=user_b.id,
            document_id=doc_b.id,
            chunk_embeddings=[(c_b.id, _unit_vec(0))],
        )
        db.commit()

        # Exact match returns only user_a's doc_a1 (isolates user_b & filters low score)
        results = vectors.similarity_search(
            user_id=user_a.id,
            query_embedding=_unit_vec(0),
            top_k=5,
            min_score=0.5,
        )
        assert [r.filename for r in results] == ["pg_ml.pdf"]

        # Document filter narrows strictly to doc_a2
        filtered = vectors.similarity_search(
            user_id=user_a.id,
            query_embedding=_unit_vec(1),
            top_k=5,
            min_score=0.5,
            document_ids=[doc_a2.id],
        )
        assert [r.filename for r in filtered] == ["pg_other.pdf"]

        # 4. 3-thread constraint + idempotency unique constraint
        t1 = conv.create_thread(user_id=user_a.id, slot_number=1, title="PG 1")
        conv.create_thread(user_id=user_a.id, slot_number=2, title="PG 2")
        conv.create_thread(user_id=user_a.id, slot_number=3, title="PG 3")
        conv.add_message(
            thread_id=t1.id,
            user_id=user_a.id,
            role="user",
            status=MessageStatus.COMPLETED.value,
            client_request_id="idem-pg-1",
            content="Hi",
            content_en="Hi",
        )
        db.commit()

        with pytest.raises(IntegrityError):
            conv.add_message(
                thread_id=t1.id,
                user_id=user_a.id,
                role="user",
                status=MessageStatus.COMPLETED.value,
                client_request_id="idem-pg-1",
                content="Dup",
                content_en="Dup",
            )
        db.rollback()

        with pytest.raises(IntegrityError):
            conv.create_thread(user_id=user_a.id, slot_number=4, title="Too many")
        db.rollback()

        # 5. PostgresSaver checkpoint roundtrip + delete_thread cleanup
        with open_checkpointer(settings, run_setup=True) as saver:
            cp_cfg = {"configurable": {"thread_id": str(t1.id), "checkpoint_ns": ""}}
            saver.put(
                cp_cfg,
                {
                    "v": 1,
                    "id": "pg-cp-1",
                    "ts": "2026-12-21T12:00:00+00:00",
                    "channel_values": {"status": "completed"},
                    "channel_versions": {},
                    "versions_seen": {},
                    "pending_sends": [],
                },
                {"source": "loop", "step": 1, "writes": {}},
                {},
            )
            assert saver.get_tuple(cp_cfg) is not None
            delete_thread_checkpoints(saver, str(t1.id))
            assert saver.get_tuple(cp_cfg) is None
    finally:
        db.rollback()
        db.close()
        engine.dispose()
