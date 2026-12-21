"""Data-access repository for user documents, quotas, DB-backed job claims, and chunks."""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from backend.documind.core.constants import (
    ACTIVE_JOB_DOCUMENT_STATUSES,
    CLAIMABLE_DOCUMENT_STATUSES,
    DocumentStatus,
)
from backend.documind.db.base import utc_now
from backend.documind.db.models.chunk import DocumentChunk
from backend.documind.db.models.document import Document

# Stable 64-bit-derived advisory lock key for global processing-job claims on PostgreSQL.
_PG_JOB_CLAIM_LOCK_NAME = "documind_v2_doc_job_claim"


class DocumentRepository:
    """Handles document metadata, quota aggregation, atomic claims, and chunk rows.

    All user-facing queries are scoped by ``user_id`` and exclude ``deleted`` tombstones
    unless explicitly requested for storage reconciliation.
    Never calls ``commit()`` or ``rollback()`` — callers own transaction boundaries.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def create_document(
        self,
        *,
        user_id: uuid.UUID,
        original_filename: str,
        storage_key: str,
        content_type: str,
        file_size_bytes: int,
        sha256_hash: str,
        status: str = DocumentStatus.UPLOADED.value,
        document_id: uuid.UUID | None = None,
    ) -> Document:
        kwargs = {
            "user_id": user_id,
            "original_filename": original_filename,
            "storage_key": storage_key,
            "content_type": content_type,
            "file_size_bytes": file_size_bytes,
            "sha256_hash": sha256_hash,
            "status": status,
        }
        if document_id is not None:
            kwargs["id"] = document_id
        doc = Document(**kwargs)
        self.db.add(doc)
        self.db.flush()
        return doc

    def get_document(
        self,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        include_deleted: bool = False,
    ) -> Document | None:
        conditions = [Document.id == document_id, Document.user_id == user_id]
        if not include_deleted:
            conditions.append(Document.status != DocumentStatus.DELETED.value)
        stmt = select(Document).where(*conditions)
        return self.db.execute(stmt).scalar_one_or_none()

    def get_document_by_hash(
        self,
        user_id: uuid.UUID,
        sha256_hash: str,
    ) -> Document | None:
        stmt = select(Document).where(
            Document.user_id == user_id,
            Document.sha256_hash == sha256_hash,
            Document.status != DocumentStatus.DELETED.value,
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def list_documents(
        self,
        user_id: uuid.UUID,
        *,
        include_deleted: bool = False,
    ) -> list[Document]:
        conditions = [Document.user_id == user_id]
        if not include_deleted:
            conditions.append(Document.status != DocumentStatus.DELETED.value)
        stmt = select(Document).where(*conditions).order_by(Document.created_at.desc())
        return list(self.db.execute(stmt).scalars().all())

    def get_existing_document_ids(
        self,
        user_id: uuid.UUID,
        document_ids: Sequence[uuid.UUID],
    ) -> list[uuid.UUID]:
        if not document_ids:
            return []
        stmt = select(Document.id).where(
            Document.user_id == user_id,
            Document.id.in_(list(document_ids)),
            Document.status != DocumentStatus.DELETED.value,
        )
        return list(self.db.execute(stmt).scalars().all())

    def get_user_usage(self, user_id: uuid.UUID) -> dict[str, int]:
        doc_stats = self.db.execute(
            select(
                func.count(Document.id),
                func.coalesce(func.sum(Document.file_size_bytes), 0),
            ).where(
                Document.user_id == user_id,
                Document.status != DocumentStatus.DELETED.value,
            )
        ).one()

        active_jobs = self.db.execute(
            select(func.count(Document.id)).where(
                Document.user_id == user_id,
                Document.status.in_(ACTIVE_JOB_DOCUMENT_STATUSES),
            )
        ).scalar_one()

        chunk_count = self.db.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.user_id == user_id)
        ).scalar_one()

        return {
            "document_count": int(doc_stats[0] or 0),
            "total_storage_bytes": int(doc_stats[1] or 0),
            "active_processing_jobs": int(active_jobs or 0),
            "chunk_count": int(chunk_count or 0),
        }

    def get_global_active_processing_jobs(self) -> int:
        count = self.db.execute(
            select(func.count(Document.id)).where(
                Document.status.in_(ACTIVE_JOB_DOCUMENT_STATUSES)
            )
        ).scalar_one()
        return int(count or 0)

    def get_global_storage_bytes(self) -> int:
        total = self.db.execute(
            select(func.coalesce(func.sum(Document.file_size_bytes), 0)).where(
                Document.status != DocumentStatus.DELETED.value
            )
        ).scalar_one()
        return int(total or 0)

    # ------------------------------------------------------------------
    # Cross-process-safe DB-backed job claiming & stale-job recovery
    # ------------------------------------------------------------------
    def acquire_global_claim_lock(self) -> bool:
        """Acquire a cross-process transaction-scoped lock before checking slot counts.

        - On PostgreSQL: uses ``pg_try_advisory_xact_lock(hashtext(...))`` which is
          automatically released at COMMIT/ROLLBACK (works safely across processes).
        - On SQLite: relies on SQLite file-level write locking within the active transaction.
        """
        bind = self.db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            locked = self.db.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtext(:lock_name))"),
                {"lock_name": _PG_JOB_CLAIM_LOCK_NAME},
            ).scalar_one()
            return bool(locked)
        return True

    def try_claim_processing_job(
        self,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        max_global_jobs: int,
        max_user_jobs: int,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        """Atomically claim a document for processing, enforcing global then per-user limits.

        Returns ``(claimed, reason_code)`` where ``reason_code`` is one of:
        ``"claimed"``, ``"not_found"``, ``"already_processing"``, ``"not_claimable"``,
        ``"global_busy"``, ``"user_busy"``.
        """
        ts = now or utc_now()
        if not self.acquire_global_claim_lock():
            return False, "global_busy"

        doc = self.get_document(document_id, user_id)
        if doc is None:
            return False, "not_found"
        if doc.status == DocumentStatus.PROCESSING.value:
            return False, "already_processing"
        if doc.status not in CLAIMABLE_DOCUMENT_STATUSES:
            return False, "not_claimable"

        # Global limit takes precedence over per-user limit.
        global_active = self.get_global_active_processing_jobs()
        if global_active >= max_global_jobs:
            return False, "global_busy"

        user_active = self.db.execute(
            select(func.count(Document.id)).where(
                Document.user_id == user_id,
                Document.status.in_(ACTIVE_JOB_DOCUMENT_STATUSES),
            )
        ).scalar_one()
        if int(user_active or 0) >= max_user_jobs:
            return False, "user_busy"

        # Conditional update guarantees no duplicate processing of the same document.
        stmt = (
            update(Document)
            .where(
                Document.id == document_id,
                Document.user_id == user_id,
                Document.status.in_(CLAIMABLE_DOCUMENT_STATUSES),
            )
            .values(
                status=DocumentStatus.PROCESSING.value,
                processing_started_at=ts,
                attempt_count=Document.attempt_count + 1,
                error_message=None,
                updated_at=ts,
            )
        )
        result = self.db.execute(stmt)
        if (result.rowcount or 0) != 1:
            return False, "already_processing"
        self.db.flush()
        self.db.refresh(doc)
        return True, "claimed"

    def list_stale_processing_documents(
        self,
        cutoff: datetime,
        *,
        user_id: uuid.UUID | None = None,
    ) -> list[Document]:
        ts_col = func.coalesce(Document.processing_started_at, Document.updated_at)
        stmt = select(Document).where(
            Document.status == DocumentStatus.PROCESSING.value,
            ts_col < cutoff,
        )
        if user_id is not None:
            stmt = stmt.where(Document.user_id == user_id)
        return list(self.db.execute(stmt).scalars().all())

    def recover_stale_processing_documents(
        self,
        cutoff: datetime,
        *,
        user_id: uuid.UUID | None = None,
        now: datetime | None = None,
    ) -> int:
        """Transition stuck PROCESSING jobs back to FAILED so they can be retried safely."""
        ts = now or utc_now()
        stale_docs = self.list_stale_processing_documents(cutoff, user_id=user_id)
        for doc in stale_docs:
            doc.status = DocumentStatus.FAILED.value
            doc.processing_started_at = None
            doc.error_message = "Processing was interrupted or timed out. Safe to retry."
            doc.updated_at = ts
        if stale_docs:
            self.db.flush()
        return len(stale_docs)

    def update_status(
        self,
        doc: Document,
        *,
        status: str,
        error_message: str | None = None,
        page_count: int | None = None,
        chunk_count: int | None = None,
        ocr_pages_processed: int | None = None,
        ocr_pages_skipped: int | None = None,
        ocr_truncated: bool | None = None,
        clear_processing_started_at: bool = True,
    ) -> Document:
        doc.status = status
        doc.error_message = error_message
        if clear_processing_started_at and status != DocumentStatus.PROCESSING.value:
            doc.processing_started_at = None
        if page_count is not None:
            doc.page_count = page_count
        if chunk_count is not None:
            doc.chunk_count = chunk_count
        if ocr_pages_processed is not None:
            doc.ocr_pages_processed = ocr_pages_processed
        if ocr_pages_skipped is not None:
            doc.ocr_pages_skipped = ocr_pages_skipped
        if ocr_truncated is not None:
            doc.ocr_truncated = ocr_truncated
        doc.updated_at = utc_now()
        self.db.flush()
        return doc

    def set_summary_cache(self, doc: Document, summary: str) -> Document:
        doc.summary_cache = summary
        doc.updated_at = utc_now()
        self.db.flush()
        return doc

    def delete_document(self, doc: Document) -> None:
        self.db.delete(doc)
        self.db.flush()

    def list_pending_storage_cleanups(self) -> list[Document]:
        """List DELETED tombstones whose storage objects still need cleanup."""
        stmt = select(Document).where(Document.status == DocumentStatus.DELETED.value)
        return list(self.db.execute(stmt).scalars().all())

    # ------------------------------------------------------------------
    # Chunks (co-located with embeddings inside same DB transaction)
    # ------------------------------------------------------------------
    def replace_chunks(
        self,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        chunks: Sequence[dict],
    ) -> list[DocumentChunk]:
        self.db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.document_id == document_id,
                DocumentChunk.user_id == user_id,
            )
        )
        rows = [
            DocumentChunk(
                document_id=document_id,
                user_id=user_id,
                chunk_index=item["chunk_index"],
                page_number=item.get("page_number"),
                content=item["content"],
                token_count=item.get("token_count", 0),
                embedding=item.get("embedding"),
            )
            for item in chunks
        ]
        self.db.add_all(rows)
        self.db.flush()
        return rows

    def list_chunks(
        self,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[DocumentChunk]:
        stmt = (
            select(DocumentChunk)
            .where(
                DocumentChunk.document_id == document_id,
                DocumentChunk.user_id == user_id,
            )
            .order_by(DocumentChunk.chunk_index.asc())
        )
        return list(self.db.execute(stmt).scalars().all())
