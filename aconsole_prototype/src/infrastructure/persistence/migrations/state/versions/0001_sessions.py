"""State revision 0001: work sessions and handovers.

``work_sessions`` is created first. ``active_node_id`` stays a nullable
column until plan nodes exist in the next revision.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    _create_work_sessions()
    _create_handovers()


def downgrade() -> None:
    op.drop_table("handovers")
    op.drop_table("work_sessions")


def _create_work_sessions() -> None:
    _ = op.create_table(
        "work_sessions",
        sa.Column("session_id", sa.Text(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("worktree_path", sa.Text(), nullable=False, unique=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("writer_tab_id", sa.Text(), nullable=True),
        sa.Column(
            "workspace_removed",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "is_isolated_worker",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("base_ref_oid", sa.Text(), nullable=True),
        sa.Column("active_node_id", sa.Text(), nullable=True),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_work_sessions_status",
        ),
        sa.CheckConstraint(
            "workspace_removed IN (0, 1)",
            name="ck_work_sessions_workspace_removed",
        ),
        sa.CheckConstraint(
            "is_isolated_worker IN (0, 1)",
            name="ck_work_sessions_is_isolated_worker",
        ),
        sqlite_strict=True,
    )


def _create_handovers() -> None:
    _ = op.create_table(
        "handovers",
        sa.Column("handover_id", sa.Text(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Text(),
            sa.ForeignKey("work_sessions.session_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_agent_id", sa.Text(), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("done_summary", sa.Text(), nullable=False),
        sa.Column(
            "decisions_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "open_questions_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "next_steps_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("diff_stat", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sqlite_strict=True,
    )
