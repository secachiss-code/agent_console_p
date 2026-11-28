import sqlalchemy as sa
from alembic import op

_ATTEMPT_STATUSES = ("running", "passed", "failed", "abandoned")
_L2_STEPS = ("spec", "patch", "test", "verify")
_EDGE_KINDS = ("blocks", "informs")
_INBOX_KINDS = ("escalation", "attempts_exhausted", "scope_request", "review_needed")


def create_plan_edges() -> None:
    _ = op.create_table(
        "plan_edges",
        sa.Column(
            "src_node_id",
            sa.Text(),
            sa.ForeignKey("plan_nodes.node_id", ondelete="CASCADE"),
            nullable=False,
            primary_key=True,
        ),
        sa.Column(
            "dst_node_id",
            sa.Text(),
            sa.ForeignKey("plan_nodes.node_id", ondelete="CASCADE"),
            nullable=False,
            primary_key=True,
        ),
        sa.Column(
            "kind",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'blocks'"),
        ),
        sa.CheckConstraint(_text_in("kind", _EDGE_KINDS), name="ck_plan_edges_kind"),
        sqlite_strict=True,
    )


def create_node_attempts() -> None:
    _ = op.create_table(
        "node_attempts",
        sa.Column("attempt_id", sa.Text(), primary_key=True),
        sa.Column(
            "node_id",
            sa.Text(),
            sa.ForeignKey("plan_nodes.node_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("base_oid", sa.Text(), nullable=False),
        sa.Column("contract_sha256", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("checkpoint_oid", sa.Text(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("started_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("ended_at_epoch_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "attempt_no BETWEEN 1 AND 4",
            name="ck_node_attempts_attempt_no",
        ),
        sa.CheckConstraint(
            _text_in("status", _ATTEMPT_STATUSES),
            name="ck_node_attempts_status",
        ),
        sa.UniqueConstraint("node_id", "attempt_no"),
        sqlite_strict=True,
    )


def create_node_step_blocks() -> None:
    _ = op.create_table(
        "node_step_blocks",
        sa.Column("block_id", sa.Text(), primary_key=True),
        sa.Column(
            "attempt_id",
            sa.Text(),
            sa.ForeignKey("node_attempts.attempt_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("prev_block_hash", sa.Text(), nullable=False),
        sa.Column("contract_sha256", sa.Text(), nullable=False),
        sa.Column("delta_sha256", sa.Text(), nullable=False),
        sa.Column("receipt_id", sa.Text(), nullable=True),
        sa.Column("diff_stat", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(_text_in("step", _L2_STEPS), name="ck_node_step_blocks_step"),
        sa.UniqueConstraint("attempt_id", "seq"),
        sqlite_strict=True,
    )


def create_gate_receipts() -> None:
    _ = op.create_table(
        "gate_receipts",
        sa.Column("receipt_id", sa.Text(), primary_key=True),
        sa.Column(
            "attempt_id",
            sa.Text(),
            sa.ForeignKey("node_attempts.attempt_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tier", sa.Integer(), nullable=False),
        sa.Column("verified_commit_oid", sa.Text(), nullable=False),
        sa.Column("state_hash", sa.Text(), nullable=False),
        sa.Column("passed", sa.Integer(), nullable=False),
        sa.Column("output_log", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint("tier IN (1, 2, 3)", name="ck_gate_receipts_tier"),
        sa.CheckConstraint("passed IN (0, 1)", name="ck_gate_receipts_passed"),
        sqlite_strict=True,
    )


def create_plan_inbox() -> None:
    _ = op.create_table(
        "plan_inbox",
        sa.Column("inbox_id", sa.Text(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.Text(),
            sa.ForeignKey("plan_topologies.plan_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", sa.Text(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "resolved",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(_text_in("kind", _INBOX_KINDS), name="ck_plan_inbox_kind"),
        sa.CheckConstraint("resolved IN (0, 1)", name="ck_plan_inbox_resolved"),
        sqlite_strict=True,
    )


def _text_in(column: str, values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"
