"""State revision 0003: approvals and session approval rules.

``down_revision`` is ``0002``. Both tables reference ``work_sessions`` and
keep ``tab_id`` so one session can hold more than one tab. ``approvals``
adds required ``session_id`` and ``UNIQUE(session_id, nonce)``.
``input_sha256`` stores the action digest. Session rules keep ``allow`` and
``deny``. Status values match ``ApprovalStatus``. Saved times are UTC epoch
milliseconds. This revision creates the schema; later use cases resolve a
pending row and apply a rule.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None

_STATUSES = ("pending", "approved", "rejected", "expired", "released_to_native")
_BEHAVIORS = ("allow", "deny")


def upgrade() -> None:
    _create_approvals()
    _create_session_approval_rules()


def downgrade() -> None:
    op.drop_table("session_approval_rules")
    op.drop_table("approvals")


def _create_approvals() -> None:
    _ = op.create_table(
        "approvals",
        sa.Column("approval_id", sa.Text(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Text(),
            sa.ForeignKey("work_sessions.session_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("nonce", sa.Text(), nullable=False),
        sa.Column("tab_id", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("command_summary", sa.Text(), nullable=False),
        sa.Column("input_sha256", sa.Text(), nullable=False),
        sa.Column(
            "risk_tags_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("resolved_by", sa.Text(), nullable=True),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("resolved_at_epoch_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(_text_in("status", _STATUSES), name="ck_approvals_status"),
        sa.UniqueConstraint("session_id", "nonce"),
        sqlite_strict=True,
    )


def _create_session_approval_rules() -> None:
    _ = op.create_table(
        "session_approval_rules",
        sa.Column("rule_id", sa.Text(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Text(),
            sa.ForeignKey("work_sessions.session_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tab_id", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("command_prefix", sa.Text(), nullable=False),
        sa.Column("behavior", sa.Text(), nullable=False),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            _text_in("behavior", _BEHAVIORS),
            name="ck_session_approval_rules_behavior",
        ),
        sqlite_strict=True,
    )


def _text_in(column: str, values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"
