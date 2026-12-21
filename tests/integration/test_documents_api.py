"""Integration tests for Module 4 documents API, DB-backed claiming, quotas, and safe delete."""

import uuid
from datetime import timedelta

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, DocumentStatus
from backend.documind.db.base import Base, utc_now
from backend.documind.db.models.document import Document
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.document_repo import DocumentRepository
from backend.documind.db.session import create_db_engine, create_session_factory, get_db
from backend.documind.documents.extractors.base import ExtractedPage
from backend.documind.documents.ocr.base import OCRProvider, OCRRunSummary
from backend.documind.main import create_app
from backend.documind.services.document_service import DocumentService
from backend.documind.storage import LocalFileStorage

ORIGIN = "http://localhost:5173"


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def doc_env(tmp_path):
    db_file = tmp_path / "docs_test.db"
    storage_dir = tmp_path / "uploads"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        public_base_url=ORIGIN,
        cookie_secure=False,
        database_url=f"sqlite:///{db_file.as_posix()}",
        local_storage_dir=storage_dir,
        max_docs_per_user=2,
        max_file_size_mb=1,
        max_total_storage_mb_per_user=1,
        max_global_concurrent_processing_jobs=1,
        max_concurrent_processing_jobs_per_user=2,
        stale_processing_timeout_minutes=5,
        enable_ocr=False,
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    app = create_app(settings)
    storage = LocalFileStorage(storage_dir)
    app.state.storage_provider = storage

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
        yield client, SessionLocal, settings, storage

    engine.dispose()


def _register_and_headers(client: TestClient, settings: Settings, email: str):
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


def test_upload_dedup_quota_download_isolation_and_coordinated_delete(doc_env):
    client, SessionLocal, settings, storage = doc_env
    user_a, headers_a = _register_and_headers(client, settings, "doc_a@example.com")
    _user_b, headers_b = _register_and_headers(client, settings, "doc_b@example.com")

    pdf_a = _make_pdf_bytes("Machine learning fundamentals for DocuMind v2 testing.")

    # Upload + process_now -> COMPLETED
    up1 = client.post(
        "/api/v1/documents?process_now=true",
        headers=headers_a,
        files={"file": ("ml_notes.pdf", pdf_a, "application/pdf")},
    )
    assert up1.status_code == 201
    doc_a_id = uuid.UUID(up1.json()["document"]["id"])
    assert up1.json()["duplicate"] is False
    assert up1.json()["document"]["status"] == DocumentStatus.COMPLETED.value
    assert up1.json()["document"]["chunk_count"] >= 1

    # Same user uploading identical file is deduplicated
    dup = client.post(
        "/api/v1/documents",
        headers=headers_a,
        files={"file": ("ml_notes_copy.pdf", pdf_a, "application/pdf")},
    )
    assert dup.status_code == 201
    assert dup.json()["duplicate"] is True
    assert dup.json()["document"]["id"] == str(doc_a_id)

    # Different user CAN upload identical bytes (user-isolated dedup!)
    up_b = client.post(
        "/api/v1/documents",
        headers=headers_b,
        files={"file": ("ml_notes.pdf", pdf_a, "application/pdf")},
    )
    assert up_b.status_code == 201
    assert up_b.json()["duplicate"] is False

    # Per-user max_docs_per_user=2 quota enforced
    pdf_a2 = _make_pdf_bytes("Second distinct document content for quota check.")
    assert (
        client.post(
            "/api/v1/documents",
            headers=headers_a,
            files={"file": ("doc2.pdf", pdf_a2, "application/pdf")},
        ).status_code
        == 201
    )
    pdf_a3 = _make_pdf_bytes("Third distinct document exceeds quota.")
    quota_err = client.post(
        "/api/v1/documents",
        headers=headers_a,
        files={"file": ("doc3.pdf", pdf_a3, "application/pdf")},
    )
    assert quota_err.status_code == 429

    # Authenticated download: owner succeeds, other user gets 404, unauth gets 401
    dl_ok = client.get(f"/api/v1/documents/{doc_a_id}/download", headers=headers_a)
    assert dl_ok.status_code == 200
    assert dl_ok.content == pdf_a
    assert "attachment" in dl_ok.headers["content-disposition"].lower()
    assert dl_ok.headers["x-content-type-options"] == "nosniff"
    assert (
        client.get(f"/api/v1/documents/{doc_a_id}/download", headers=headers_b).status_code
        == 404
    )
    assert client.get(f"/api/v1/documents/{doc_a_id}/download").status_code == 401

    # Add historical message citing doc_a, then verify delete preserves message & flags citation
    with SessionLocal() as db:
        conv = ConversationRepository(db)
        thread = conv.create_thread(user_id=user_a, slot_number=1, title="Test")
        conv.replace_thread_document_filters(thread.id, [doc_a_id])
        conv.add_message(
            thread_id=thread.id,
            user_id=user_a,
            role="assistant",
            content="Cited answer",
            content_en="Cited answer",
            citations=[{"document_id": str(doc_a_id), "filename": "ml_notes.pdf", "page": 1}],
        )
        storage_key = db.get(Document, doc_a_id).storage_key
        db.commit()
        thread_id = thread.id

    delete_res = client.delete(f"/api/v1/documents/{doc_a_id}", headers=headers_a)
    assert delete_res.status_code == 200
    assert delete_res.json()["storage_cleaned"] is True
    assert delete_res.json()["citations_marked_deleted"] == 1
    assert storage.exists(storage_key=storage_key) is False

    with SessionLocal() as db:
        conv = ConversationRepository(db)
        msgs = conv.list_messages(thread_id, user_a)
        assert len(msgs) == 1
        assert msgs[0].citations[0]["document_deleted"] is True
        assert conv.get_thread_document_ids(thread_id, user_a) == []
        assert db.get(Document, doc_a_id) is None  # hard-deleted after clean storage delete


def test_db_backed_global_concurrency_stale_recovery_and_orphan_cleanup(doc_env):
    _, SessionLocal, settings, storage = doc_env

    # Create two users and documents via service layer directly
    with SessionLocal() as db:
        from backend.documind.db.repositories.auth_repo import AuthRepository

        auth = AuthRepository(db)
        u1 = auth.create_user(email="c1@example.com", password_hash="h")
        u2 = auth.create_user(email="c2@example.com", password_hash="h")
        db.commit()

        svc = DocumentService(db, settings, storage)
        d1 = svc.upload_document(
            user_id=u1.id,
            filename="one.pdf",
            data=_make_pdf_bytes("First document text for concurrency check."),
        ).document
        d2 = svc.upload_document(
            user_id=u2.id,
            filename="two.pdf",
            data=_make_pdf_bytes("Second document text for concurrency check."),
        ).document

        # Simulate d1 already PROCESSING (active)
        repo = DocumentRepository(db)
        claimed, reason = repo.try_claim_processing_job(
            document_id=d1.id,
            user_id=u1.id,
            max_global_jobs=1,
            max_user_jobs=2,
        )
        assert claimed is True and reason == "claimed"
        db.commit()

        # Duplicate claim on same doc fails
        claimed_dup, reason_dup = repo.try_claim_processing_job(
            document_id=d1.id,
            user_id=u1.id,
            max_global_jobs=1,
            max_user_jobs=2,
        )
        assert claimed_dup is False and reason_dup == "already_processing"

        # Global limit (1) blocks user 2 even though user 2 has 0 active jobs
        claimed_u2, reason_u2 = repo.try_claim_processing_job(
            document_id=d2.id,
            user_id=u2.id,
            max_global_jobs=1,
            max_user_jobs=2,
        )
        assert claimed_u2 is False and reason_u2 == "global_busy"

        # Simulate stale processing timeout -> recovers d1 to FAILED -> safe retry works!
        d1_row = db.get(Document, d1.id)
        d1_row.processing_started_at = utc_now() - timedelta(minutes=10)
        db.commit()

        assert svc.recover_stale_jobs() == 1
        assert db.get(Document, d1.id).status == DocumentStatus.FAILED.value

        retried = svc.claim_and_process(d1.id, u1.id)
        assert retried.status == DocumentStatus.COMPLETED.value
        assert retried.attempt_count == 2

        # Upload orphan cleanup when DB insert fails
        class _FailingRepo(DocumentRepository):
            def create_document(self, **_kwargs):
                raise RuntimeError("simulated DB failure")

        svc_fail = DocumentService(db, settings, storage)
        svc_fail.doc_repo = _FailingRepo(db)
        before_files = list(storage.base_dir.rglob("*"))
        with pytest.raises(RuntimeError, match="simulated DB failure"):
            svc_fail.upload_document(
                user_id=u1.id,
                filename="orphan.txt",
                data=b"orphan file content should be deleted",
            )
        after_files = [p for p in storage.base_dir.rglob("*") if p.is_file()]
        before_only_files = [p for p in before_files if p.is_file()]
        assert len(after_files) == len(before_only_files)


class _TruncatingOCR(OCRProvider):
    def apply_ocr(
        self,
        *,
        pdf_bytes: bytes,
        pages: list[ExtractedPage],
        max_ocr_pages: int,
        truncate_on_limit: bool = True,
    ) -> OCRRunSummary:
        return OCRRunSummary(
            ocr_pages_eligible=20,
            ocr_pages_processed=15,
            ocr_pages_skipped=5,
            ocr_truncated=True,
        )


def test_partial_ocr_sets_partially_processed_and_failed_storage_delete_keeps_tombstone(doc_env):
    _, SessionLocal, settings, storage = doc_env

    with SessionLocal() as db:
        from backend.documind.db.repositories.auth_repo import AuthRepository

        user = AuthRepository(db).create_user(email="ocr@example.com", password_hash="h")
        db.commit()

        svc = DocumentService(db, settings, storage, ocr_provider=_TruncatingOCR())
        doc = svc.upload_document(
            user_id=user.id,
            filename="scanned.pdf",
            data=_make_pdf_bytes("Digital cover page text for partial OCR test."),
        ).document
        processed = svc.claim_and_process(doc.id, user.id)
        assert processed.status == DocumentStatus.PARTIALLY_PROCESSED.value
        assert processed.ocr_pages_processed == 15
        assert processed.ocr_pages_skipped == 5
        assert processed.ocr_truncated is True

        # Simulate storage delete failure -> DELETED tombstone retained for reconciliation
        class _BrokenDeleteStorage(LocalFileStorage):
            def delete(self, *, storage_key: str) -> bool:
                raise RuntimeError("transient cloud outage")

        svc_del = DocumentService(db, settings, _BrokenDeleteStorage(storage.base_dir))
        del_result = svc_del.delete_document(doc.id, user.id)
        assert del_result.storage_cleaned is False

        tombstone = db.execute(select(Document).where(Document.id == doc.id)).scalar_one()
        assert tombstone.status == DocumentStatus.DELETED.value
        assert svc_del.doc_repo.list_documents(user.id) == []
        assert len(svc_del.doc_repo.list_pending_storage_cleanups()) == 1
