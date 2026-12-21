"""Unit tests for the 4 pragmatic repositories and LocalVectorRepository."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, DocumentStatus
from backend.documind.db.base import Base, utc_now
from backend.documind.db.repositories import (
    AuthRepository,
    ConversationRepository,
    DocumentRepository,
    create_vector_repository,
)
from backend.documind.db.session import create_db_engine, create_session_factory


def _make_session(tmp_path):
    db_file = tmp_path / "repo_test.db"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        database_url=f"sqlite:///{db_file.as_posix()}",
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    return engine, SessionLocal()


def _unit_vec(idx: int, dims: int = 1536) -> list[float]:
    vec = [0.0] * dims
    vec[idx] = 1.0
    return vec


def test_auth_repository_users_and_sessions_and_no_auto_commit(tmp_path):
    engine, db = _make_session(tmp_path)
    try:
        repo = AuthRepository(db)
        user = repo.create_user(
            email="Alice@Example.COM ",
            password_hash="argon2-hash",
            full_name="Alice",
        )
        assert user.email == "alice@example.com"

        # Repositories never commit: rollback removes flushed user
        db.rollback()
        assert repo.get_user_by_email("alice@example.com") is None

        user = repo.create_user(
            email="alice@example.com",
            password_hash="argon2-hash",
            full_name="Alice",
        )
        sess = repo.create_session(
            user_id=user.id,
            token_hash="a" * 64,
            csrf_token_hash="c" * 64,
            expires_at=utc_now() + timedelta(hours=24),
        )
        db.commit()

        active = repo.get_active_session_by_hash("a" * 64)
        assert active is not None
        assert active.user.id == user.id

        assert repo.revoke_session(sess.id) == 1
        db.commit()
        assert repo.get_active_session_by_hash("a" * 64) is None

        # Expired session should never resolve as active
        repo.create_session(
            user_id=user.id,
            token_hash="b" * 64,
            csrf_token_hash="d" * 64,
            expires_at=utc_now() - timedelta(minutes=1),
        )
        db.commit()
        assert repo.get_active_session_by_hash("b" * 64) is None
        assert repo.delete_expired_sessions() == 1
        db.commit()
    finally:
        db.close()
        engine.dispose()


def test_conversation_repository_thread_slots_isolation_and_citation_retention(tmp_path):
    engine, db = _make_session(tmp_path)
    try:
        auth = AuthRepository(db)
        conv = ConversationRepository(db)
        docs = DocumentRepository(db)

        user_a = auth.create_user(email="a@example.com", password_hash="h1")
        user_b = auth.create_user(email="b@example.com", password_hash="h2")

        # 3 valid thread slots for user_a
        t1 = conv.create_thread(user_id=user_a.id, slot_number=1, title="One")
        conv.create_thread(user_id=user_a.id, slot_number=2, title="Two")
        conv.create_thread(user_id=user_a.id, slot_number=3, title="Three")
        db.commit()
        assert conv.get_occupied_slots(user_a.id) == {1, 2, 3}

        # User B cannot access User A's thread
        assert conv.get_thread(t1.id, user_b.id) is None

        # Slot 4 violates DB CHECK constraint
        with pytest.raises(IntegrityError):
            conv.create_thread(user_id=user_a.id, slot_number=4, title="Invalid")
        db.rollback()

        # Duplicate slot 1 violates DB UNIQUE constraint
        with pytest.raises(IntegrityError):
            conv.create_thread(user_id=user_a.id, slot_number=1, title="Dup")
        db.rollback()

        # Create document + filter + message citing it
        doc = docs.create_document(
            user_id=user_a.id,
            original_filename="paper.pdf",
            storage_key=f"users/{user_a.id}/docs/{uuid.uuid4()}/paper.pdf",
            content_type="application/pdf",
            file_size_bytes=1234,
            sha256_hash="1" * 64,
            status=DocumentStatus.COMPLETED.value,
        )
        conv.replace_thread_document_filters(t1.id, [doc.id])
        msg = conv.add_message(
            thread_id=t1.id,
            user_id=user_a.id,
            role="assistant",
            content="Answer text",
            content_en="Answer text",
            citations=[{"document_id": str(doc.id), "filename": "paper.pdf", "page": 2}],
            token_count=10,
        )
        conv.upsert_summary(
            thread_id=t1.id,
            summary_text="Prior context",
            last_summarized_message_id=msg.id,
            token_count=4,
        )
        db.commit()

        assert conv.get_thread_document_ids(t1.id, user_a.id) == [doc.id]
        assert conv.get_summary(t1.id, user_a.id).summary_text == "Prior context"

        # Deleting document flags citation as deleted without removing message
        assert conv.mark_document_deleted_in_citations(user_a.id, doc.id) == 1
        docs.delete_document(doc)
        db.commit()

        messages = conv.list_messages(t1.id, user_a.id)
        assert len(messages) == 1
        assert messages[0].citations[0]["document_deleted"] is True
        assert conv.get_thread_document_ids(t1.id, user_a.id) == []

        # Reset clears messages and summary while keeping thread row
        assert conv.clear_thread_history(t1.id, user_a.id) == 1
        db.commit()
        assert conv.list_messages(t1.id, user_a.id) == []
        assert conv.get_summary(t1.id, user_a.id) is None
        assert conv.get_thread(t1.id, user_a.id) is not None
    finally:
        db.close()
        engine.dispose()


def test_document_and_vector_repository_isolation_and_filtering(tmp_path):
    engine, db = _make_session(tmp_path)
    try:
        auth = AuthRepository(db)
        docs = DocumentRepository(db)
        vectors = create_vector_repository(db)

        user_a = auth.create_user(email="va@example.com", password_hash="h1")
        user_b = auth.create_user(email="vb@example.com", password_hash="h2")

        doc_a1 = docs.create_document(
            user_id=user_a.id,
            original_filename="ml.pdf",
            storage_key=f"users/{user_a.id}/ml.pdf",
            content_type="application/pdf",
            file_size_bytes=500,
            sha256_hash="a" * 64,
            status=DocumentStatus.COMPLETED.value,
        )
        doc_a2 = docs.create_document(
            user_id=user_a.id,
            original_filename="health.pdf",
            storage_key=f"users/{user_a.id}/health.pdf",
            content_type="application/pdf",
            file_size_bytes=700,
            sha256_hash="b" * 64,
            status=DocumentStatus.COMPLETED.value,
        )
        doc_a_pending = docs.create_document(
            user_id=user_a.id,
            original_filename="pending.pdf",
            storage_key=f"users/{user_a.id}/pending.pdf",
            content_type="application/pdf",
            file_size_bytes=300,
            sha256_hash="c" * 64,
            status=DocumentStatus.UPLOADED.value,
        )
        doc_b = docs.create_document(
            user_id=user_b.id,
            original_filename="secret.pdf",
            storage_key=f"users/{user_b.id}/secret.pdf",
            content_type="application/pdf",
            file_size_bytes=900,
            sha256_hash="a" * 64,  # same hash allowed for different user
            status=DocumentStatus.COMPLETED.value,
        )

        c_a1 = docs.replace_chunks(
            document_id=doc_a1.id,
            user_id=user_a.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "ML chunk", "token_count": 5}],
        )[0]
        c_a2 = docs.replace_chunks(
            document_id=doc_a2.id,
            user_id=user_a.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "Health chunk", "token_count": 5}],
        )[0]
        c_pending = docs.replace_chunks(
            document_id=doc_a_pending.id,
            user_id=user_a.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "Pending", "token_count": 5}],
        )[0]
        c_b = docs.replace_chunks(
            document_id=doc_b.id,
            user_id=user_b.id,
            chunks=[{"chunk_index": 0, "page_number": 1, "content": "User B secret", "token_count": 5}],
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
            user_id=user_a.id,
            document_id=doc_a_pending.id,
            chunk_embeddings=[(c_pending.id, _unit_vec(0))],
        )
        vectors.upsert_embeddings(
            user_id=user_b.id,
            document_id=doc_b.id,
            chunk_embeddings=[(c_b.id, _unit_vec(0))],
        )
        db.commit()

        # Quota aggregation
        usage = docs.get_user_usage(user_a.id)
        assert usage == {
            "document_count": 3,
            "total_storage_bytes": 1500,
            "active_processing_jobs": 0,
            "chunk_count": 3,
        }
        assert docs.get_global_storage_bytes() == 2400

        # Search strictly returns only user_a's READY doc matching vector
        results = vectors.similarity_search(
            user_id=user_a.id,
            query_embedding=_unit_vec(0),
            top_k=5,
            min_score=0.5,
        )
        assert [r.filename for r in results] == ["ml.pdf"]
        assert results[0].page_number == 1

        # Optional thread document filter narrows results
        filtered = vectors.similarity_search(
            user_id=user_a.id,
            query_embedding=_unit_vec(0),
            top_k=5,
            min_score=0.0,
            document_ids=[doc_a2.id],
        )
        assert [r.filename for r in filtered] == ["health.pdf"]

        # Deleting by doc removes chunks atomically for that user only
        assert vectors.delete_by_document(user_id=user_b.id, document_id=doc_a1.id) == 0
        assert vectors.delete_by_document(user_id=user_a.id, document_id=doc_a1.id) == 1
        db.commit()
        assert docs.list_chunks(doc_a1.id, user_a.id) == []
    finally:
        db.close()
        engine.dispose()
