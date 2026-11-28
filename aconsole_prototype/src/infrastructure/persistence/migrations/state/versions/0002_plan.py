"""State revision 0002: the plan graph, L2 attempts, and gate receipts.

``down_revision`` is ``0001``. Tables are created in dependency order.
Phase, node status, attempt status, and L2 step CHECK lists match
``TopologyPhase``, ``NodeStatus``, ``AttemptStatus``, and ``L2StepCursor``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from infrastructure.persistence.migrations.state.plan_details import (
    create_gate_receipts,
    create_node_attempts,
    create_node_step_blocks,
    create_plan_edges,
    create_plan_inbox,
)

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None

_PHASES = ("draft", "frozen", "completed", "aborted")
_NODE_STATUSES = (
    "pending",
    "in_progress",
    "verifying",
    "blocked",
    "failed",
    "done",
    "accepted",
    "superseded",
    "cancelled",
)


def upgrade() -> None:
    _create_plan_topologies()
    _create_plan_nodes()
    create_plan_edges()
    create_node_attempts()
    create_node_step_blocks()
    create_gate_receipts()
    create_plan_inbox()


def downgrade() -> None:
    op.drop_table("plan_inbox")
    op.drop_table("gate_receipts")
    op.drop_table("node_step_blocks")
    op.drop_table("node_attempts")
    op.drop_table("plan_edges")
    op.drop_table("plan_nodes")
    op.drop_table("plan_topologies")


class _Real(sa.Float[float]):
    """DDL word REAL. ``sa.REAL()`` leaves the Python type parameter unknown."""

    __visit_name__: str = "REAL"


def _create_plan_topologies() -> None:
    _ = op.create_table(
        "plan_topologies",
        sa.Column("plan_id", sa.Text(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("phase", sa.Text(), nullable=False),
        sa.Column(
            "baseline_nodes",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "gross_added",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "growth_limit_ratio",
            _Real(),
            nullable=False,
            server_default=sa.text("0.20"),
        ),
        sa.Column("contract_sha256", sa.Text(), nullable=True),
        sa.Column("gates_sha256", sa.Text(), nullable=True),
        sa.Column("frozen_at_epoch_ms", sa.Integer(), nullable=True),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(_text_in("phase", _PHASES), name="ck_plan_topologies_phase"),
        sqlite_strict=True,
    )


def _create_plan_nodes() -> None:
    _ = op.create_table(
        "plan_nodes",
        sa.Column("node_id", sa.Text(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Text(),
            sa.ForeignKey("plan_topologies.plan_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_node_id",
            sa.Text(),
            sa.ForeignKey("plan_nodes.node_id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("node_key", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "paths_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "artifact_paths_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("invariants", sa.Text(), nullable=True),
        sa.Column("gate_profile_json", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "review_required",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "max_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("4"),
        ),
        sa.Column(
            "attempts_used",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "priority",
            _Real(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column("lease_id", sa.Text(), nullable=True),
        sa.Column("fence", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_tab_id", sa.Text(), nullable=True),
        sa.Column(
            "lease_expires_at_epoch_ms",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("accepted_commit_oid", sa.Text(), nullable=True),
        sa.Column("accepted_report_ref", sa.Text(), nullable=True),
        sa.Column("superseded_by_node_id", sa.Text(), nullable=True),
        sa.Column("model_override", sa.Text(), nullable=True),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint("level IN (0, 1)", name="ck_plan_nodes_level"),
        sa.CheckConstraint(
            _text_in("status", _NODE_STATUSES),
            name="ck_plan_nodes_status",
        ),
        sa.CheckConstraint(
            "review_required IN (0, 1)",
            name="ck_plan_nodes_review_required",
        ),
        sa.UniqueConstraint("plan_id", "node_key"),
        sqlite_strict=True,
    )


def _text_in(column: str, values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"
