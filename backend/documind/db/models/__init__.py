"""ORM models package — importing this registers all tables on Base.metadata."""

from backend.documind.db.models.chunk import DocumentChunk
from backend.documind.db.models.document import Document
from backend.documind.db.models.message import Message
from backend.documind.db.models.session import AuthSession
from backend.documind.db.models.thread import ChatThread, ThreadDocumentFilter
from backend.documind.db.models.thread_summary import ThreadSummary
from backend.documind.db.models.user import User

__all__ = [
    "AuthSession",
    "ChatThread",
    "Document",
    "DocumentChunk",
    "Message",
    "ThreadDocumentFilter",
    "ThreadSummary",
    "User",
]
