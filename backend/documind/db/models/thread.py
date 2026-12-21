"""Persistent chat thread (slots 1–3) and optional document filter models."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.documind.core.constants import (
    MAX_THREAD_SLOT,
    MIN_THREAD_SLOT,
    LanguageMode,
)
from backend.documind.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from backend.documind.db.types import UUIDType


class ChatThread(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Each registered user may maintain at most three persistent threads (slots 1..3)."""

    __tablename__ = "chat_threads"
    __table_args__ = (
        UniqueConstraint("user_id", "slot_number", name="uq_chat_threads_user_slot"),
        CheckConstraint(
            f"slot_number >= {MIN_THREAD_SLOT} AND slot_number <= {MAX_THREAD_SLOT}",
            name="ck_chat_threads_slot_range",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    slot_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="New Chat")
    language_mode: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default=LanguageMode.AUTO.value,
    )
    active_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user = relationship("User", back_populates="threads")
    messages = relationship(
        "Message",
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    summary = relationship(
        "ThreadSummary",
        back_populates="thread",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    document_filters = relationship(
        "ThreadDocumentFilter",
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ThreadDocumentFilter(Base):
    """Optional join table restricting a thread's retrieval to selected documents.

    Absence of rows for a thread means all ready documents in the user's shared
    workspace are searchable.
    """

    __tablename__ = "thread_document_filters"

    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("chat_threads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    )

    thread = relationship("ChatThread", back_populates="document_filters")
    document = relationship("Document", back_populates="thread_filters")
