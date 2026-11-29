"""State revision 0006: the token usage ledger with idempotent writes.

``down_revision`` is ``0005``. ``token_usage_events`` keeps one row per
observed provider event. ``event_fingerprint`` is unique so a repeated
delivery, hook restart, or cursor replay cannot add the same usage twice.
``event_id`` remains the primary key and attribution columns keep the
project, work session, plan node, tab, agent, and model that produced the
event. All counters reject negative values. ``cost_usd_est`` stays nullable
because providers do not always report a price. Times are UTC epoch
milliseconds. The project/time lookup index is created after the table and
ends with ``event_id`` so the same key orders ties and covers the row.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None

_SOURCES = ("hook", "statusline", "usage_log", "step_submit", "mcp", "obscura")
_COUNTERS = (
    "fresh_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "mcp_calls",
    "mcp_bytes",
)


def upgrade() -> None:
    _create_token_usage_events()
    op.create_index(
        "idx_token_usage_project_time",
        "token_usage_events",
        ["project_id", "recorded_at_epoch_ms", "event_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_token_usage_project_time", table_name="token_usage_events")
    op.drop_table("token_usage_events")


class _Real(sa.Float[float]):
    """DDL word REAL. ``sa.REAL()`` leaves the Python type parameter unknown."""

    __visit_name__: str = "REAL"


def _create_token_usage_events() -> None:
    _ = op.create_table(
        "token_usage_events",
        sa.Column("event_id", sa.Text(), primary_key=True),
        sa.Column("event_fingerprint", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("work_session_id", sa.Text(), nullable=True),
        sa.Column("plan_id", sa.Text(), nullable=True),
        sa.Column("plan_node_id", sa.Text(), nullable=True),
        sa.Column("attempt_no", sa.Integer(), nullable=True),
        sa.Column("tab_id", sa.Text(), nullable=False),
        sa.Column("agent_kind", sa.Text(), nullable=False),
        sa.Column("model_name", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "fresh_input_tokens",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "cache_read_tokens",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "cache_write_tokens",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "output_tokens",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("mcp_calls", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("mcp_bytes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_usd_est", _Real(), nullable=True),
        sa.Column("recorded_at_epoch_ms", sa.Integer(), nullable=False),
        sa.UniqueConstraint("event_fingerprint"),
        sa.CheckConstraint(
            _text_in("source", _SOURCES),
            name="ck_token_usage_events_source",
        ),
        *(
            sa.CheckConstraint(
                f"{counter} >= 0",
                name=f"ck_token_usage_events_{counter}",
            )
            for counter in _COUNTERS
        ),
        sqlite_strict=True,
    )


def _text_in(column: str, values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"
