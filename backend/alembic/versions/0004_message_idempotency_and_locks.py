"""Add message status/idempotency key and thread execution lock columns.

Revision ID: 0004_msg_idempotency_locks
Revises: 0003_document_lifecycle
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_msg_idempotency_locks"
down_revision: str | None = "0003_document_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.add_column(
            "chat_threads",
            sa.Column("active_request_id", sa.String(length=64), nullable=True),
        )
        op.add_column(
            "chat_threads",
            sa.Column("active_started_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.add_column(
            "messages",
            sa.Column(
                "status",
                sa.String(length=20),
                nullable=False,
                server_default="completed",
            ),
        )
        op.add_column(
            "messages",
            sa.Column("client_request_id", sa.String(length=64), nullable=True),
        )
        op.create_unique_constraint(
            "uq_messages_thread_role_request_id",
            "messages",
            ["thread_id", "role", "client_request_id"],
        )
    else:
        with op.batch_alter_table("chat_threads") as batch_op:
            batch_op.add_column(
                sa.Column("active_request_id", sa.String(length=64), nullable=True)
            )
            batch_op.add_column(
                sa.Column("active_started_at", sa.DateTime(timezone=True), nullable=True)
            )
        with op.batch_alter_table("messages") as batch_op:
            batch_op.add_column(
                sa.Column(
                    "status",
                    sa.String(length=20),
                    nullable=False,
                    server_default="completed",
                )
            )
            batch_op.add_column(
                sa.Column("client_request_id", sa.String(length=64), nullable=True)
            )
            batch_op.create_unique_constraint(
                "uq_messages_thread_role_request_id",
                ["thread_id", "role", "client_request_id"],
            )


def downgrade() -> None:
    with op.batch_alter_table("messages") as batch_op:
        batch_op.drop_constraint("uq_messages_thread_role_request_id", type_="unique")
        batch_op.drop_column("client_request_id")
        batch_op.drop_column("status")

    with op.batch_alter_table("chat_threads") as batch_op:
        batch_op.drop_column("active_started_at")
        batch_op.drop_column("active_request_id")
