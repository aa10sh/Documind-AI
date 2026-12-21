"""Shared workspace usage and summarization schemas."""

import uuid

from pydantic import BaseModel


class WorkspaceUsageResponse(BaseModel):
    document_count: int
    max_docs_per_user: int
    total_storage_bytes: int
    max_total_storage_bytes_per_user: int
    active_processing_jobs: int
    max_concurrent_processing_jobs_per_user: int
    chunk_count: int
    thread_count: int
    max_threads_per_user: int


class DocumentSummaryResponse(BaseModel):
    document_id: uuid.UUID
    filename: str
    summary: str
    cached: bool
    used_map_reduce: bool
