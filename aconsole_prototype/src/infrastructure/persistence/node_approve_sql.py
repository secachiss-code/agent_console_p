"""SQL used by the H19 verification approval.

Every read is scoped through the receipt's attempt and the attempt's node, so a
receipt id from another node or project is indistinguishable from a missing
receipt. The conditional node update repeats the VERIFYING predicate, so only
the first writer can commit the transition even if two approvals race.
"""

from __future__ import annotations

from infrastructure.persistence.plan_sql import NODE_COLUMNS

SELECT_SCOPED_NODE = " ".join(
    (
        "SELECT",
        ", ".join(f"nodes.{column}" for column in NODE_COLUMNS),
        "FROM plan_nodes AS nodes",
        "JOIN plan_topologies AS plans ON plans.plan_id = nodes.plan_id",
        "WHERE nodes.node_id = ? AND plans.project_id = ?",
    )
)

SELECT_CURRENT_ATTEMPT = " ".join(
    (
        "SELECT attempt_id, attempt_no, status FROM node_attempts",
        "WHERE node_id = ? AND attempt_no = ?",
    )
)

SELECT_SCOPED_RECEIPT = " ".join(
    (
        "SELECT receipts.receipt_id, receipts.attempt_id, receipts.tier,",
        "receipts.verified_commit_oid, receipts.state_hash, receipts.passed,",
        "receipts.output_log, receipts.created_at_epoch_ms, attempts.node_id",
        "FROM gate_receipts AS receipts",
        "JOIN node_attempts AS attempts ON attempts.attempt_id = receipts.attempt_id",
        "JOIN plan_nodes AS nodes ON nodes.node_id = attempts.node_id",
        "JOIN plan_topologies AS plans ON plans.plan_id = nodes.plan_id",
        "WHERE receipts.receipt_id = ? AND attempts.node_id = ?",
        "AND plans.project_id = ?",
    )
)

APPROVE_NODE_IF_VERSION = " ".join(
    (
        "UPDATE plan_nodes SET",
        "status = ?, updated_at_epoch_ms = ?, version = version + 1",
        "WHERE node_id = ? AND plan_id = ? AND version = ? AND status = ?",
    )
)

__all__ = [
    "APPROVE_NODE_IF_VERSION",
    "SELECT_CURRENT_ATTEMPT",
    "SELECT_SCOPED_NODE",
    "SELECT_SCOPED_RECEIPT",
]
