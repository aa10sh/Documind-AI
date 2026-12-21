"""Pragmatic domain repositories (transaction commit/rollback owned by services)."""

from backend.documind.db.repositories.auth_repo import AuthRepository
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.document_repo import DocumentRepository
from backend.documind.db.repositories.local_vector_repo import LocalVectorRepository
from backend.documind.db.repositories.pgvector_repo import PgVectorRepository
from backend.documind.db.repositories.vector_base import (
    RetrievedChunk,
    VectorStoreRepository,
    create_vector_repository,
)

__all__ = [
    "AuthRepository",
    "ConversationRepository",
    "DocumentRepository",
    "LocalVectorRepository",
    "PgVectorRepository",
    "RetrievedChunk",
    "VectorStoreRepository",
    "create_vector_repository",
]
