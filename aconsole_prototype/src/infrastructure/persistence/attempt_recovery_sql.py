"""SQL used by the H08 boot recovery.

The read joins each running attempt to its plan node and project, so an
attempt from another project is never visible. The node predicate keeps every
lease owned by the current boot out of the result and treats a stored NULL boot
as a legacy row from a previous run. Both writes are conditional: an attempt
must still be running and a node must still carry the inspected version and a
stale boot id.
"""

from __future__ import annotations

SELECT_STALE_ATTEMPTS = " ".join(
    (
        "SELECT a.attempt_id, a.node_id, a.attempt_no,",
        "n.plan_id, n.node_key, n.status, n.lease_id, n.lease_tab_id,",
        "n.lease_boot_id, n.fence, n.attempts_used, n.max_attempts, n.version",
        "FROM node_attempts AS a",
        "JOIN plan_nodes AS n ON n.node_id = a.node_id",
        "JOIN plan_topologies AS p ON p.plan_id = n.plan_id",
        "WHERE p.project_id = ?",
        "AND a.status = ?",
        "AND (n.lease_boot_id IS NULL OR n.lease_boot_id <> ?)",
        "ORDER BY a.node_id, a.attempt_no, a.attempt_id",
    )
)

ABANDON_ATTEMPT = " ".join(
    (
        "UPDATE node_attempts",
        "SET status = ?, ended_at_epoch_ms = ?, failure_reason = ?",
        "WHERE attempt_id = ? AND status = ?",
    )
)

RETURN_STALE_NODE = " ".join(
    (
        "UPDATE plan_nodes SET",
        "status = ?, updated_at_epoch_ms = ?, version = version + 1,",
        "lease_id = NULL, lease_tab_id = NULL, lease_boot_id = NULL,",
        "lease_expires_at_epoch_ms = 0",
        "WHERE node_id = ? AND plan_id = ? AND version = ?",
        "AND (lease_boot_id IS NULL OR lease_boot_id <> ?)",
    )
)

__all__ = ["ABANDON_ATTEMPT", "RETURN_STALE_NODE", "SELECT_STALE_ATTEMPTS"]
