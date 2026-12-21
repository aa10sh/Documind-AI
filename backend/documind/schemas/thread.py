"""Pydantic v2 schemas for persistent threads (slots 1–3) and doc filters."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.documind.core.constants import LanguageMode


class ThreadCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(default="New Chat", min_length=1, max_length=120)
    language_mode: LanguageMode = LanguageMode.AUTO


class ThreadUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=120)
    language_mode: LanguageMode | None = None


class ThreadDocumentFilterRequest(BaseModel):
    document_ids: list[uuid.UUID] = Field(default_factory=list)


class ThreadResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slot_number: int
    title: str
    language_mode: str
    document_ids: list[uuid.UUID]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_orm_thread(cls, thread) -> "ThreadResponse":
        doc_ids = [f.document_id for f in (thread.document_filters or [])]
        return cls(
            id=thread.id,
            slot_number=thread.slot_number,
            title=thread.title,
            language_mode=thread.language_mode,
            document_ids=doc_ids,
            created_at=thread.created_at,
            updated_at=thread.updated_at,
        )


class ThreadListResponse(BaseModel):
    threads: list[ThreadResponse]
    max_threads: int = 3


class ThreadResetResponse(BaseModel):
    thread_id: uuid.UUID
    deleted_messages: int
    checkpoints_cleared: bool
    message: str = "Thread history and execution state reset."


class ThreadDeleteResponse(BaseModel):
    thread_id: uuid.UUID
    deleted: bool = True
    checkpoints_cleared: bool
    message: str = "Thread deleted and slot freed."
