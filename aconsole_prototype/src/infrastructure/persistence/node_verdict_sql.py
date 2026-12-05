"""SQL used by the H25 gate-verdict writer.

The node read joins the topology, so another project's node id is
indistinguishable from a missing node. The node update repeats the inspected
version, previous status, and fence. The attempt update repeats the attempt
identity and its running status.
"""

from __future__ import annotations

from infrastructure.persistence.node_approve_sql import SELECT_SCOPED_NODE

SELECT_ATTEMPT = " ".join(
    (
        "SELECT attempt_id, node_id, attempt_no, status",
        "FROM node_attempts WHERE attempt_id = ?",
    )
)

UPDATE_NODE = " ".join(
    (
        "UPDATE plan_nodes SET",
        "status = ?, lease_expires_at_epoch_ms = ?,",
        "updated_at_epoch_ms = ?, version = version + 1",
        "WHERE node_id = ? AND plan_id = ? AND version = ?",
        "AND status = ? AND fence = ?",
    )
)

UPDATE_ATTEMPT = " ".join(
    (
        "UPDATE node_attempts SET",
        "status = ?, ended_at_epoch_ms = ?, failure_reason = ?,",
        "checkpoint_oid = ?",
        "WHERE attempt_id = ? AND node_id = ? AND attempt_no = ?",
        "AND status = 'running'",
    )
)

__all__ = [
    "SELECT_ATTEMPT",
    "SELECT_SCOPED_NODE",
    "UPDATE_ATTEMPT",
    "UPDATE_NODE",
]
