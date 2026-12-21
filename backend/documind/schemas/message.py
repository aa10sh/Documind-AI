"""Pydantic v2 schemas for chat messages, citations, and turn responses."""

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from backend.documind.core.constants import LanguageMode, MessageInputType


class AskMessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(..., min_length=1, max_length=6000)
    input_type: MessageInputType = MessageInputType.TEXT
    language_mode: LanguageMode | None = None
    client_request_id: str | None = Field(default=None, min_length=1, max_length=64)


class CitationResponse(BaseModel):
    document_id: str
    filename: str
    page_number: int | None = None
    chunk_index: int | None = None
    score: float | None = None
    document_deleted: bool = False


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    thread_id: uuid.UUID
    role: str
    status: str
    client_request_id: str | None
    input_type: str
    original_language: str
    content: str
    citations: list[dict[str, Any]]
    token_count: int
    created_at: datetime

    @field_serializer("created_at")
    def _serialize_created_at_utc(self, value: datetime) -> str:
        # SQLite drops tzinfo on read; explicitly tag naive datetimes as UTC so browsers
        # convert accurately to the user's local timezone.
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


class MessageListResponse(BaseModel):
    thread_id: uuid.UUID
    messages: list[MessageResponse]


class ChatTurnResponse(BaseModel):
    request_id: str
    user_message: MessageResponse
    assistant_message: MessageResponse
    citations: list[dict[str, Any]]
    detected_language: str
    total_input_tokens: int
    reused_cached_response: bool = False
