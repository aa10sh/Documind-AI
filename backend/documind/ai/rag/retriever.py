"""User- and document-scoped RAG retriever preserving citation metadata."""

import re
import uuid
from collections.abc import Sequence

from backend.documind.ai.providers.embedding_provider import EmbeddingProvider
from backend.documind.db.repositories.vector_base import (
    RetrievedChunk,
    VectorStoreRepository,
)

# Broad document-overview/meta queries naturally score low on dense cosine
# similarity (e.g., ~0.15-0.25 with text-embedding-3-small) because document
# text rarely contains phrases like "this document is about".
_OVERVIEW_QUERY_RE = re.compile(
    r"\b("
    r"about\s+this\s+(?:document|doc|pdf|file|resume|cv|paper|report)|"
    r"what\s+is\s+this\s+(?:document|doc|pdf|file|resume|cv|paper|report)|"
    r"what\s+does\s+this\s+(?:document|doc|pdf|file|resume|cv|paper|report)\s+(?:say|contain|cover|discuss)|"
    r"whose\s+(?:document|doc|pdf|file|resume|cv|paper|report)|"
    r"which\s+person\s+is|"
    r"who\s+is\s+(?:this|the\s+person|mentioned|discussed)|"
    r"summari[sz]e|summary|overview|main\s+topic|key\s+points"
    r")\b",
    re.IGNORECASE,
)


def is_overview_query(query: str) -> bool:
    """Return True for broad document-level questions asking what a file is about."""
    return bool(_OVERVIEW_QUERY_RE.search(query or ""))


class RAGRetriever:
    """Embeds a canonical English query and retrieves scored chunks for one user."""

    def __init__(
        self,
        *,
        embedding_provider: EmbeddingProvider,
        vector_repo: VectorStoreRepository,
        top_k: int = 5,
        min_similarity_score: float = 0.20,
    ) -> None:
        self.embedding_provider = embedding_provider
        self.vector_repo = vector_repo
        self.top_k = top_k
        self.min_similarity_score = min_similarity_score

    def retrieve(
        self,
        *,
        user_id: uuid.UUID,
        query: str,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> list[RetrievedChunk]:
        effective_k = self.top_k if top_k is None else top_k
        effective_min = self.min_similarity_score if min_score is None else min_score
        query_vector = self.embedding_provider.embed_query(query)
        results = self.vector_repo.similarity_search(
            user_id=user_id,
            query_embedding=query_vector,
            top_k=effective_k,
            min_score=effective_min,
            document_ids=document_ids,
        )
        # Fallback strictly for broad document-overview questions when threshold yields 0 hits.
        if not results and effective_min > 0.0 and is_overview_query(query):
            results = self.vector_repo.similarity_search(
                user_id=user_id,
                query_embedding=query_vector,
                top_k=effective_k,
                min_score=0.0,
                document_ids=document_ids,
            )
        return results
