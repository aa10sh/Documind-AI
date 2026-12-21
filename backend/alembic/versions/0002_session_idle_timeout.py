"""Add last_seen_at to sessions for configurable idle session expiration.

Revision ID: 0002_session_idle_timeout
Revises: 0001_initial_schema
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_session_idle_timeout"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.add_column(
            "sessions",
            sa.Column(
                "last_seen_at",
                sa.DateTime(timezone=True),
                nullable=True,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
        )
        op.execute("UPDATE sessions SET last_seen_at = created_at WHERE last_seen_at IS NULL")
        op.alter_column("sessions", "last_seen_at", nullable=False, server_default=None)
    else:
        with op.batch_alter_table("sessions") as batch_op:
            batch_op.add_column(
                sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True)
            )
        op.execute("UPDATE sessions SET last_seen_at = created_at WHERE last_seen_at IS NULL")
        with op.batch_alter_table("sessions") as batch_op:
            batch_op.alter_column("last_seen_at", nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("sessions") as batch_op:
        batch_op.drop_column("last_seen_at")
