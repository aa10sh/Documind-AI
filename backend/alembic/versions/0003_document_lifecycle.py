"""Update document statuses and add processing_started_at / attempt_count for DB-backed claiming.

Revision ID: 0003_document_lifecycle
Revises: 0002_session_idle_timeout
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_document_lifecycle"
down_revision: str | None = "0002_session_idle_timeout"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.alter_column(
            "documents",
            "status",
            existing_type=sa.String(length=20),
            type_=sa.String(length=32),
            server_default="uploaded",
            existing_nullable=False,
        )
        op.add_column(
            "documents",
            sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.add_column(
            "documents",
            sa.Column(
                "attempt_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
        )
    else:
        with op.batch_alter_table("documents") as batch_op:
            batch_op.alter_column(
                "status",
                existing_type=sa.String(length=20),
                type_=sa.String(length=32),
                server_default="uploaded",
                existing_nullable=False,
            )
            batch_op.add_column(
                sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True)
            )
            batch_op.add_column(
                sa.Column(
                    "attempt_count",
                    sa.Integer(),
                    nullable=False,
                    server_default="0",
                )
            )

    op.execute("UPDATE documents SET status = 'uploaded' WHERE status = 'pending'")
    op.execute("UPDATE documents SET status = 'completed' WHERE status = 'ready'")


def downgrade() -> None:
    op.execute("UPDATE documents SET status = 'pending' WHERE status = 'uploaded'")
    op.execute("UPDATE documents SET status = 'ready' WHERE status IN ('completed', 'partially_processed')")
    op.execute("UPDATE documents SET status = 'failed' WHERE status = 'deleted'")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("attempt_count")
        batch_op.drop_column("processing_started_at")
        batch_op.alter_column(
            "status",
            existing_type=sa.String(length=32),
            type_=sa.String(length=20),
            server_default="pending",
            existing_nullable=False,
        )
