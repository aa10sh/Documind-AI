"""Canonical persistent chat message ORM model."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.documind.core.constants import (
    LanguageCode,
    MessageInputType,
    MessageStatus,
)
from backend.documind.db.base import Base, UUIDPrimaryKeyMixin, utc_now
from backend.documind.db.types import JSONType, UUIDType


class Message(UUIDPrimaryKeyMixin, Base):
    """Canonical source for permanent UI conversation history (independent of checkpoints)."""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_thread_created", "thread_id", "created_at"),
        UniqueConstraint(
            "thread_id",
            "role",
            "client_request_id",
            name="uq_messages_thread_role_request_id",
        ),
    )

    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("chat_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=MessageStatus.COMPLETED.value,
    )
    client_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=MessageInputType.TEXT.value,
    )
    original_language: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default=LanguageCode.ENGLISH.value,
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_en: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType,
        nullable=False,
        default=list,
    )
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONType,
        nullable=False,
        default=dict,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    thread = relationship("ChatThread", back_populates="messages")
