"""Swappable vector storage interface decoupling retrieval from storage engine."""

import uuid
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class RetrievedChunk:
    """Chunk search result carrying citation metadata and cosine similarity score."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    chunk_index: int
    page_number: int | None
    content: str
    token_count: int
    score: float


class VectorStoreRepository(ABC):
    """Abstract vector repository sharing the caller's SQLAlchemy Session.

    Never calls ``commit()`` or ``rollback()`` — callers own transaction boundaries.
    """

    @abstractmethod
    def upsert_embeddings(
        self,
        *,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
        chunk_embeddings: Sequence[tuple[uuid.UUID, list[float]]],
    ) -> int:
        """Attach embeddings to existing chunk rows owned by (user_id, document_id)."""

    @abstractmethod
    def similarity_search(
        self,
        *,
        user_id: uuid.UUID,
        query_embedding: Sequence[float],
        top_k: int = 5,
        min_score: float = 0.0,
        document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[RetrievedChunk]:
        """Return top-k relevant chunks strictly isolated to ``user_id``."""

    @abstractmethod
    def delete_by_document(
        self,
        *,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> int:
        """Delete chunks/embeddings belonging to (user_id, document_id)."""


def create_vector_repository(db: Session) -> VectorStoreRepository:
    """Select pgvector on PostgreSQL or cosine fallback on SQLite automatically."""
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "sqlite"
    if dialect_name == "postgresql":
        from backend.documind.db.repositories.pgvector_repo import PgVectorRepository

        return PgVectorRepository(db)

    from backend.documind.db.repositories.local_vector_repo import LocalVectorRepository

    return LocalVectorRepository(db)
