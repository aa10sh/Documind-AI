"""SQLite / offline cosine-similarity implementation of VectorStoreRepository."""

import math
import uuid
from collections.abc import Sequence

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from backend.documind.core.constants import SEARCHABLE_DOCUMENT_STATUSES
from backend.documind.db.models.chunk import DocumentChunk
from backend.documind.db.models.document import Document
from backend.documind.db.repositories.vector_base import (
    RetrievedChunk,
    VectorStoreRepository,
)


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class LocalVectorRepository(VectorStoreRepository):
    """Pure-Python cosine search over SQLite JSON embeddings for local dev/tests.

    Enforces the exact same user isolation, document filtering, ready-status,
    and threshold semantics as ``PgVectorRepository``. Never used in production.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def upsert_embeddings(
        self,
        *,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
        chunk_embeddings: Sequence[tuple[uuid.UUID, list[float]]],
    ) -> int:
        updated = 0
        for chunk_id, embedding in chunk_embeddings:
            stmt = (
                update(DocumentChunk)
                .where(
                    DocumentChunk.id == chunk_id,
                    DocumentChunk.document_id == document_id,
                    DocumentChunk.user_id == user_id,
                )
                .values(embedding=embedding)
            )
            result = self.db.execute(stmt)
            updated += result.rowcount or 0
        if updated:
            self.db.flush()
        return updated

    def similarity_search(
        self,
        *,
        user_id: uuid.UUID,
        query_embedding: Sequence[float],
        top_k: int = 5,
        min_score: float = 0.0,
        document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[RetrievedChunk]:
        if document_ids is not None and len(document_ids) == 0:
            return []

        stmt = (
            select(DocumentChunk, Document.original_filename)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.user_id == user_id,
                Document.user_id == user_id,
                Document.status.in_(SEARCHABLE_DOCUMENT_STATUSES),
                DocumentChunk.embedding.is_not(None),
            )
        )
        if document_ids is not None:
            stmt = stmt.where(DocumentChunk.document_id.in_(list(document_ids)))

        scored: list[RetrievedChunk] = []
        for chunk, filename in self.db.execute(stmt).all():
            if not chunk.embedding:
                continue
            score = _cosine_similarity(query_embedding, chunk.embedding)
            if score < min_score:
                continue
            scored.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    filename=filename,
                    chunk_index=chunk.chunk_index,
                    page_number=chunk.page_number,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    score=score,
                )
            )

        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:top_k]

    def delete_by_document(
        self,
        *,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> int:
        stmt = delete(DocumentChunk).where(
            DocumentChunk.user_id == user_id,
            DocumentChunk.document_id == document_id,
        )
        result = self.db.execute(stmt)
        self.db.flush()
        return result.rowcount or 0
