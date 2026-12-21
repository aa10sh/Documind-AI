"""Rolling compressed conversation summary ORM model (one per thread)."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.documind.db.base import Base, utc_now
from backend.documind.db.types import UUIDType


class ThreadSummary(Base):
    __tablename__ = "thread_summaries"

    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("chat_threads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    summary_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_summarized_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType(),
        ForeignKey("messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    thread = relationship("ChatThread", back_populates="summary")
