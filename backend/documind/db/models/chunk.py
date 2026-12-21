"""Document chunk and embedding vector ORM model."""

import uuid

from sqlalchemy import ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.documind.db.base import Base, UUIDPrimaryKeyMixin
from backend.documind.db.types import EmbeddingVectorType, UUIDType


class DocumentChunk(UUIDPrimaryKeyMixin, Base):
    """Stores extracted chunk text, page metadata, and vector embedding together.

    Co-locating text and embedding in PostgreSQL/pgvector enables atomic ACID
    ingestion and deletion with strict user-level isolation.
    """

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_chunks_doc_index"),
        Index("ix_chunks_user_doc", "user_id", "document_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType(),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(
        EmbeddingVectorType(1536),
        nullable=True,
    )

    document = relationship("Document", back_populates="chunks")
