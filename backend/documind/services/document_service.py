"""Document lifecycle service: upload, dedup, quotas, DB-backed claiming, ingestion, delete.

Key safeguards:
- Cross-process-safe DB-backed job claiming (PostgreSQL advisory xact lock; SQLite
  atomic write tx). Global concurrency limit takes precedence over per-user limit.
- Upload orphan cleanup: deletes uploaded storage object if DB persistence fails.
- Safe coordinated deletion: DB marks DELETED + removes filters + flags retained
  message citations + deletes chunks/vectors BEFORE deleting the storage object.
  If storage deletion fails, the DELETED tombstone remains for reconciliation.
- Explicit statuses: UPLOADED, PROCESSING, COMPLETED, PARTIALLY_PROCESSED, FAILED, DELETED.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import PurePath

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.documind.core.config import Settings
from backend.documind.core.constants import DocumentStatus
from backend.documind.core.exceptions import (
    BadRequestError,
    ConflictError,
    ExternalServiceError,
    NotFoundError,
    QuotaExceededError,
)
from backend.documind.core.logging import logger
from backend.documind.db.base import utc_now
from backend.documind.db.models.document import Document
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.document_repo import DocumentRepository
from backend.documind.db.repositories.vector_base import create_vector_repository
from backend.documind.documents.chunker import chunk_pages
from backend.documind.documents.extractors.base import extract_document_pages
from backend.documind.documents.ocr import OCRProvider, create_ocr_provider
from backend.documind.documents.preprocessor import preprocess_pages
from backend.documind.documents.validators import validate_document_upload
from backend.documind.storage.base import FileStorageProvider, build_storage_key

EmbedFn = Callable[[list[str]], list[list[float]]]


@dataclass(frozen=True)
class UploadResult:
    document: Document
    duplicate: bool


@dataclass(frozen=True)
class DeleteResult:
    document_id: uuid.UUID
    storage_cleaned: bool
    citations_marked_deleted: int


class DocumentService:
    """Owns document workflows and DB transaction boundaries."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        storage: FileStorageProvider,
        *,
        ocr_provider: OCRProvider | None = None,
        embed_fn: EmbedFn | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.storage = storage
        self.ocr_provider = (
            ocr_provider if ocr_provider is not None else create_ocr_provider(settings)
        )
        self.embed_fn = embed_fn
        self.doc_repo = DocumentRepository(db)
        self.conv_repo = ConversationRepository(db)
        self.vector_repo = create_vector_repository(db)

    # ------------------------------------------------------------------
    # Stale-job recovery & listing
    # ------------------------------------------------------------------
    def recover_stale_jobs(self, *, user_id: uuid.UUID | None = None) -> int:
        """Reset interrupted PROCESSING jobs older than stale timeout to FAILED."""
        cutoff = utc_now() - timedelta(
            minutes=self.settings.stale_processing_timeout_minutes
        )
        try:
            recovered = self.doc_repo.recover_stale_processing_documents(
                cutoff,
                user_id=user_id,
            )
            if recovered:
                self.db.commit()
                logger.warning(f"Recovered {recovered} stale document processing job(s)")
            return recovered
        except Exception:
            self.db.rollback()
            raise

    def list_documents(self, user_id: uuid.UUID) -> list[Document]:
        self.recover_stale_jobs(user_id=user_id)
        return self.doc_repo.list_documents(user_id)

    def get_document(self, document_id: uuid.UUID, user_id: uuid.UUID) -> Document:
        doc = self.doc_repo.get_document(document_id, user_id)
        if doc is None:
            raise NotFoundError("Document was not found.")
        return doc

    # ------------------------------------------------------------------
    # Upload with validation, deduplication, quotas & orphan cleanup
    # ------------------------------------------------------------------
    def upload_document(
        self,
        *,
        user_id: uuid.UUID,
        filename: str | None,
        data: bytes,
        declared_content_type: str | None = None,
    ) -> UploadResult:
        validated = validate_document_upload(
            filename=filename,
            data=data,
            max_file_size_bytes=self.settings.max_file_size_bytes,
            declared_content_type=declared_content_type,
        )

        # User-isolated SHA-256 deduplication
        existing = self.doc_repo.get_document_by_hash(user_id, validated.sha256_hash)
        if existing is not None:
            logger.info(f"Duplicate document skipped (document_id={existing.id})")
            return UploadResult(document=existing, duplicate=True)

        # Enforce per-user document count and total storage quotas
        usage = self.doc_repo.get_user_usage(user_id)
        if usage["document_count"] >= self.settings.max_docs_per_user:
            raise QuotaExceededError(
                f"Maximum limit of {self.settings.max_docs_per_user} documents reached.",
                details={"limit": self.settings.max_docs_per_user},
            )
        projected_bytes = usage["total_storage_bytes"] + validated.size_bytes
        if projected_bytes > self.settings.max_total_storage_bytes_per_user:
            raise QuotaExceededError(
                f"Total storage limit of {self.settings.max_total_storage_mb_per_user} MB exceeded.",
                details={
                    "limit_mb": self.settings.max_total_storage_mb_per_user,
                    "current_bytes": usage["total_storage_bytes"],
                },
            )

        global_bytes = self.doc_repo.get_global_storage_bytes() + validated.size_bytes
        warn_bytes = self.settings.global_storage_warning_mb * 1024 * 1024
        if global_bytes >= warn_bytes:
            logger.warning(
                f"Global document storage nearing Supabase quota "
                f"({global_bytes / (1024 * 1024):.1f} MB)"
            )

        doc_id = uuid.uuid4()
        storage_key = build_storage_key(
            user_id=user_id,
            document_id=doc_id,
            extension=validated.extension,
        )

        # 1. Persist file in private storage first
        self.storage.upload(
            storage_key=storage_key,
            data=validated.data,
            content_type=validated.content_type,
        )

        # 2. Persist metadata in DB; clean up storage object if DB fails!
        try:
            doc = self.doc_repo.create_document(
                document_id=doc_id,
                user_id=user_id,
                original_filename=validated.original_filename,
                storage_key=storage_key,
                content_type=validated.content_type,
                file_size_bytes=validated.size_bytes,
                sha256_hash=validated.sha256_hash,
                status=DocumentStatus.UPLOADED.value,
            )
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            self._safe_cleanup_orphan(storage_key)
            dup = self.doc_repo.get_document_by_hash(user_id, validated.sha256_hash)
            if dup is not None:
                return UploadResult(document=dup, duplicate=True)
            raise ConflictError("Document upload conflicted with an existing record.") from exc
        except Exception:
            self.db.rollback()
            self._safe_cleanup_orphan(storage_key)
            raise

        logger.info(f"Document uploaded (document_id={doc.id}, bytes={validated.size_bytes})")
        return UploadResult(document=doc, duplicate=False)

    def _safe_cleanup_orphan(self, storage_key: str) -> None:
        try:
            self.storage.delete(storage_key=storage_key)
            logger.info(f"Cleaned up orphaned upload object (key={storage_key})")
        except (ExternalServiceError, OSError, RuntimeError):
            logger.error(
                f"ORPHAN_STORAGE_OBJECT: manual cleanup required for key={storage_key}"
            )

    # ------------------------------------------------------------------
    # Cross-process-safe claim & processing pipeline
    # ------------------------------------------------------------------
    def claim_and_process(
        self,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> Document:
        """Atomically claim a document via DB locks, then extract, OCR, chunk, and persist."""
        self.recover_stale_jobs()

        try:
            claimed, reason = self.doc_repo.try_claim_processing_job(
                document_id=document_id,
                user_id=user_id,
                max_global_jobs=self.settings.max_global_concurrent_processing_jobs,
                max_user_jobs=self.settings.max_concurrent_processing_jobs_per_user,
            )
            if not claimed:
                self.db.rollback()
                self._raise_claim_error(reason)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        doc = self.get_document(document_id, user_id)
        return self._run_processing_pipeline(doc)

    @staticmethod
    def _raise_claim_error(reason: str) -> None:
        if reason == "not_found":
            raise NotFoundError("Document was not found.")
        if reason == "already_processing":
            raise ConflictError("Document is already being processed.")
        if reason == "not_claimable":
            raise ConflictError("Document is not in a processable state.")
        if reason == "global_busy":
            raise QuotaExceededError(
                "Server is currently processing another document. Please retry shortly.",
                details={"reason": "global_concurrency_limit"},
            )
        if reason == "user_busy":
            raise QuotaExceededError(
                "Maximum concurrent processing jobs for your workspace reached.",
                details={"reason": "user_concurrency_limit"},
            )
        raise ConflictError("Could not claim document for processing.")

    def _run_processing_pipeline(self, doc: Document) -> Document:
        try:
            raw_bytes = self.storage.download(storage_key=doc.storage_key)
            extension = PurePath(doc.original_filename).suffix.lower()

            pages = extract_document_pages(
                extension=extension,
                data=raw_bytes,
                min_text_chars_per_page=self.settings.ocr_min_text_chars_per_page,
            )

            ocr_processed = 0
            ocr_skipped = 0
            ocr_truncated = False
            if extension == ".pdf" and self.ocr_provider is not None:
                ocr_summary = self.ocr_provider.apply_ocr(
                    pdf_bytes=raw_bytes,
                    pages=pages,
                    max_ocr_pages=self.settings.max_ocr_pages,
                    truncate_on_limit=self.settings.ocr_truncate_on_limit,
                )
                ocr_processed = ocr_summary.ocr_pages_processed
                ocr_skipped = ocr_summary.ocr_pages_skipped
                ocr_truncated = ocr_summary.ocr_truncated

            preprocess_pages(pages)
            chunks = chunk_pages(
                pages,
                chunk_size_tokens=self.settings.chunk_size_tokens,
                chunk_overlap_tokens=self.settings.chunk_overlap_tokens,
                model_name=self.settings.openai_chat_model,
            )

            if not chunks:
                raise BadRequestError(
                    "No readable text could be extracted from this document."
                )

            embeddings: list[list[float]] | None = None
            if self.embed_fn is not None:
                embeddings = self.embed_fn([chunk.content for chunk in chunks])
                if len(embeddings) != len(chunks):
                    raise ExternalServiceError(
                        "Embedding provider returned an unexpected vector count."
                    )

            chunk_payloads = [
                {
                    "chunk_index": chunk.chunk_index,
                    "page_number": chunk.page_number,
                    "content": chunk.content,
                    "token_count": chunk.token_count,
                    "embedding": embeddings[idx] if embeddings is not None else None,
                }
                for idx, chunk in enumerate(chunks)
            ]

            final_status = (
                DocumentStatus.PARTIALLY_PROCESSED.value
                if ocr_truncated
                else DocumentStatus.COMPLETED.value
            )
            error_msg = (
                f"Processed with OCR limit: {ocr_skipped} OCR-eligible page(s) skipped."
                if ocr_truncated
                else None
            )

            self.doc_repo.replace_chunks(
                document_id=doc.id,
                user_id=doc.user_id,
                chunks=chunk_payloads,
            )
            self.doc_repo.update_status(
                doc,
                status=final_status,
                error_message=error_msg,
                page_count=len(pages),
                chunk_count=len(chunk_payloads),
                ocr_pages_processed=ocr_processed,
                ocr_pages_skipped=ocr_skipped,
                ocr_truncated=ocr_truncated,
            )
            self.db.commit()
            logger.info(
                f"Document processed (document_id={doc.id}, status={final_status}, "
                f"pages={len(pages)}, chunks={len(chunk_payloads)})"
            )
            return doc

        except Exception as exc:
            self.db.rollback()
            safe_reason = (
                exc.message
                if isinstance(exc, BadRequestError | ExternalServiceError)
                else f"Processing failed ({type(exc).__name__})."
            )
            try:
                failed_doc = self.doc_repo.get_document(
                    doc.id,
                    doc.user_id,
                    include_deleted=True,
                )
                if (
                    failed_doc is not None
                    and failed_doc.status != DocumentStatus.DELETED.value
                ):
                    self.doc_repo.update_status(
                        failed_doc,
                        status=DocumentStatus.FAILED.value,
                        error_message=safe_reason,
                    )
                    self.db.commit()
                    return failed_doc
            except SQLAlchemyError:
                self.db.rollback()
                logger.exception(f"Failed to record FAILED status for document_id={doc.id}")
            raise

    # ------------------------------------------------------------------
    # Authenticated download
    # ------------------------------------------------------------------
    def download_document(
        self,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> tuple[Document, bytes]:
        doc = self.get_document(document_id, user_id)
        data = self.storage.download(storage_key=doc.storage_key)
        return doc, data

    # ------------------------------------------------------------------
    # Safe coordinated deletion (DB first -> Storage -> final row cleanup)
    # ------------------------------------------------------------------
    def delete_document(
        self,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> DeleteResult:
        """Coordinate deletion across DB, vectors, citations, and private storage.

        1. DB transaction marks status=DELETED, clears thread filters, marks citations
           inside retained historical messages as ``document_deleted=True``, and
           deletes all chunks/embeddings. (Original file is NOT deleted until DB commits!)
        2. External storage deletes the original object.
        3. On storage success, hard-deletes the tombstone DB row so the hash can be
           re-uploaded cleanly later. On storage failure, preserves DELETED tombstone
           so reconciliation can retry deletion safely.
        """
        doc = self.get_document(document_id, user_id)
        storage_key = doc.storage_key

        try:
            citations_updated = self.conv_repo.mark_document_deleted_in_citations(
                user_id,
                doc.id,
            )
            self.vector_repo.delete_by_document(user_id=user_id, document_id=doc.id)
            doc.chunk_count = 0
            self.doc_repo.update_status(
                doc,
                status=DocumentStatus.DELETED.value,
                error_message="Storage cleanup pending.",
            )
            # Clear optional thread document filter references while keeping thread intact.
            from sqlalchemy import delete

            from backend.documind.db.models.thread import ThreadDocumentFilter

            self.db.execute(
                delete(ThreadDocumentFilter).where(
                    ThreadDocumentFilter.document_id == doc.id
                )
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        storage_cleaned = False
        try:
            storage_cleaned = self.storage.delete(storage_key=storage_key)
        except (ExternalServiceError, OSError, RuntimeError):
            logger.error(
                f"STORAGE_CLEANUP_PENDING: document_id={document_id} key={storage_key}"
            )

        if storage_cleaned:
            try:
                tombstone = self.doc_repo.get_document(
                    document_id,
                    user_id,
                    include_deleted=True,
                )
                if tombstone is not None:
                    self.doc_repo.delete_document(tombstone)
                    self.db.commit()
            except SQLAlchemyError:
                self.db.rollback()
                logger.warning(
                    f"Could not finalize tombstone row removal for document_id={document_id}"
                )

        logger.info(
            f"Document deletion coordinated (document_id={document_id}, "
            f"storage_cleaned={storage_cleaned}, citations_marked={citations_updated})"
        )
        return DeleteResult(
            document_id=document_id,
            storage_cleaned=storage_cleaned,
            citations_marked_deleted=citations_updated,
        )
