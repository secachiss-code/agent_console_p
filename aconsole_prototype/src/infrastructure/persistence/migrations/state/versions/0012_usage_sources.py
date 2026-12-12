"""State revision 0012: provider sessions whose token usage belongs to this project.

``down_revision`` is ``0011``. One row binds a provider session (a Claude
transcript, a Codex rollout, an OpenCode session) to an AConsole session and
keeps the confirmed read position. Position and usage events live in the same
file, so one transaction saves both. ``is_complete`` is 1 after the last read that
follows the exit of the CLI; other rows are read again when the project opens.
``unlinked`` marks a CLI that AConsole could not bind to a provider session.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    _ = op.create_table(
        "usage_sources",
        sa.Column("agent_kind", sa.Text(), nullable=False),
        sa.Column("provider_session_id", sa.Text(), nullable=False),
        sa.Column("work_session_id", sa.Text(), nullable=False),
        sa.Column("log_path", sa.Text(), nullable=True),
        sa.Column("executable", sa.Text(), nullable=True),
        sa.Column("cursor_json", sa.Text(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("is_complete", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("agent_kind", "provider_session_id"),
        sa.CheckConstraint(
            "state IN ('linked', 'read', 'unavailable', 'unlinked')",
            name="ck_usage_sources_state",
        ),
        sa.CheckConstraint("is_complete IN (0, 1)", name="ck_usage_sources_is_complete"),
        sqlite_strict=True,
    )
    op.create_index("idx_usage_sources_session", "usage_sources", ["work_session_id"])


def downgrade() -> None:
    op.drop_index("idx_usage_sources_session", table_name="usage_sources")
    op.drop_table("usage_sources")
