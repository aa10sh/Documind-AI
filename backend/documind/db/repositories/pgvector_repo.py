"""Production PostgreSQL + pgvector implementation of VectorStoreRepository."""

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


class PgVectorRepository(VectorStoreRepository):
    """Uses native pgvector cosine distance (<=>) with strict SQL user scoping."""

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

        distance_expr = DocumentChunk.embedding.cosine_distance(list(query_embedding))
        similarity_expr = (1.0 - distance_expr).label("score")

        stmt = (
            select(DocumentChunk, Document.original_filename, similarity_expr)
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

        stmt = stmt.order_by(distance_expr.asc()).limit(top_k)

        results: list[RetrievedChunk] = []
        for chunk, filename, score in self.db.execute(stmt).all():
            score_val = float(score or 0.0)
            if score_val < min_score:
                continue
            results.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    filename=filename,
                    chunk_index=chunk.chunk_index,
                    page_number=chunk.page_number,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    score=score_val,
                )
            )
        return results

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
