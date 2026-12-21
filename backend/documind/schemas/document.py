"""Document management Pydantic v2 API schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str
    content_type: str
    file_size_bytes: int
    sha256_hash: str
    page_count: int
    chunk_count: int
    ocr_pages_processed: int
    ocr_pages_skipped: int
    ocr_truncated: bool
    status: str
    attempt_count: int
    error_message: str | None
    has_summary_cache: bool = False
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_orm_doc(cls, doc) -> "DocumentResponse":
        return cls(
            id=doc.id,
            original_filename=doc.original_filename,
            content_type=doc.content_type,
            file_size_bytes=doc.file_size_bytes,
            sha256_hash=doc.sha256_hash,
            page_count=doc.page_count,
            chunk_count=doc.chunk_count,
            ocr_pages_processed=doc.ocr_pages_processed,
            ocr_pages_skipped=doc.ocr_pages_skipped,
            ocr_truncated=doc.ocr_truncated,
            status=doc.status,
            attempt_count=doc.attempt_count,
            error_message=doc.error_message,
            has_summary_cache=bool(doc.summary_cache),
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )


class DocumentUploadResponse(BaseModel):
    document: DocumentResponse
    duplicate: bool = False
    message: str


class DocumentListResponse(BaseModel):
    documents: list[DocumentResponse]


class DocumentDeleteResponse(BaseModel):
    document_id: uuid.UUID
    deleted: bool
    storage_cleaned: bool
    citations_marked_deleted: int
    message: str
