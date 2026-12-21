"""Initial schema: users, sessions, threads, messages, summaries, documents, chunks.

PostgreSQL uses native UUID, JSONB, pgvector Vector(1536), and an HNSW cosine index.
SQLite (local dev/tests only) falls back to CHAR(36) and JSON without pgvector.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid_type(is_pg: bool) -> sa.types.TypeEngine:
    return postgresql.UUID(as_uuid=True) if is_pg else sa.CHAR(36)


def _json_type(is_pg: bool) -> sa.types.TypeEngine:
    return postgresql.JSONB() if is_pg else sa.JSON()


def _embedding_type(is_pg: bool) -> sa.types.TypeEngine:
    return Vector(1536) if is_pg else sa.JSON()


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    uuid_t = _uuid_type(is_pg)
    json_t = _json_type(is_pg)
    emb_t = _embedding_type(is_pg)

    # 1. users
    op.create_table(
        "users",
        sa.Column("id", uuid_t, primary_key=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column(
            "preferred_language",
            sa.String(length=10),
            nullable=False,
            server_default="auto",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    # 2. sessions
    op.create_table(
        "sessions",
        sa.Column("id", uuid_t, primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            uuid_t,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_token_hash", "sessions", ["token_hash"], unique=True)
    op.create_index(
        "ix_sessions_user_active",
        "sessions",
        ["user_id", "revoked_at", "expires_at"],
    )

    # 3. chat_threads (max 3 slots per user)
    op.create_table(
        "chat_threads",
        sa.Column("id", uuid_t, primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            uuid_t,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("slot_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False, server_default="New Chat"),
        sa.Column(
            "language_mode",
            sa.String(length=10),
            nullable=False,
            server_default="auto",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "slot_number", name="uq_chat_threads_user_slot"),
        sa.CheckConstraint(
            "slot_number >= 1 AND slot_number <= 3",
            name="ck_chat_threads_slot_range",
        ),
    )
    op.create_index("ix_chat_threads_user_id", "chat_threads", ["user_id"])

    # 4. documents
    op.create_table(
        "documents",
        sa.Column("id", uuid_t, primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            uuid_t,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False, unique=True),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256_hash", sa.String(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ocr_pages_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ocr_pages_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ocr_truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("summary_cache", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "sha256_hash", name="uq_documents_user_sha256"),
    )
    op.create_index("ix_documents_user_id", "documents", ["user_id"])
    op.create_index("ix_documents_user_status", "documents", ["user_id", "status"])

    # 5. thread_document_filters
    op.create_table(
        "thread_document_filters",
        sa.Column(
            "thread_id",
            uuid_t,
            sa.ForeignKey("chat_threads.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "document_id",
            uuid_t,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )

    # 6. messages
    op.create_table(
        "messages",
        sa.Column("id", uuid_t, primary_key=True, nullable=False),
        sa.Column(
            "thread_id",
            uuid_t,
            sa.ForeignKey("chat_threads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            uuid_t,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("input_type", sa.String(length=16), nullable=False, server_default="text"),
        sa.Column(
            "original_language",
            sa.String(length=10),
            nullable=False,
            server_default="en",
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_en", sa.Text(), nullable=False),
        sa.Column("citations", json_t, nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata", json_t, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_messages_thread_id", "messages", ["thread_id"])
    op.create_index("ix_messages_user_id", "messages", ["user_id"])
    op.create_index("ix_messages_thread_created", "messages", ["thread_id", "created_at"])

    # 7. thread_summaries
    op.create_table(
        "thread_summaries",
        sa.Column(
            "thread_id",
            uuid_t,
            sa.ForeignKey("chat_threads.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("summary_text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "last_summarized_message_id",
            uuid_t,
            sa.ForeignKey("messages.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    # 8. document_chunks (co-located text + embedding)
    op.create_table(
        "document_chunks",
        sa.Column("id", uuid_t, primary_key=True, nullable=False),
        sa.Column(
            "document_id",
            uuid_t,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            uuid_t,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("embedding", emb_t, nullable=True),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_chunks_doc_index"),
    )
    op.create_index("ix_document_chunks_document_id", "document_chunks", ["document_id"])
    op.create_index("ix_document_chunks_user_id", "document_chunks", ["user_id"])
    op.create_index("ix_chunks_user_doc", "document_chunks", ["user_id", "document_id"])

    if is_pg:
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw "
            "ON document_chunks USING hnsw (embedding vector_cosine_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw")

    op.drop_table("document_chunks")
    op.drop_table("thread_summaries")
    op.drop_table("messages")
    op.drop_table("thread_document_filters")
    op.drop_table("documents")
    op.drop_table("chat_threads")
    op.drop_table("sessions")
    op.drop_table("users")
