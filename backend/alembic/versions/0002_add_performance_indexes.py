"""Add composite indexes for sessions list and message history queries

Revision ID: 0002_add_performance_indexes
Revises: 0001_initial_erd
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_add_performance_indexes"
down_revision: str | Sequence[str] | None = "0001_initial_erd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_analysis_sessions_user_updated",
        "analysis_sessions",
        ["user_id", "updated_at"],
    )
    op.create_index(
        "ix_messages_session_created",
        "messages",
        ["session_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_messages_session_created", table_name="messages")
    op.drop_index("ix_analysis_sessions_user_updated", table_name="analysis_sessions")
