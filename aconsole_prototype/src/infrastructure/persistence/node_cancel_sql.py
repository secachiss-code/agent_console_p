"""SQL used by the H18 node cancellation.

Both writes are conditional. The node update matches the inspected version,
previous status, and fence and advances the fence in the same statement. The
attempt update only touches rows that are still running, so terminal attempt
history is preserved.
"""

from __future__ import annotations

CANCEL_NODE_IF_VERSION = " ".join(
    (
        "UPDATE plan_nodes SET",
        "status = ?, fence = ?, updated_at_epoch_ms = ?,",
        "lease_id = NULL, lease_tab_id = NULL, lease_boot_id = NULL,",
        "lease_expires_at_epoch_ms = 0, version = version + 1",
        "WHERE node_id = ? AND plan_id = ? AND version = ? AND status = ?",
        "AND fence = ?",
    )
)

SELECT_RUNNING_ATTEMPTS = " ".join(
    (
        "SELECT attempt_id FROM node_attempts",
        "WHERE node_id = ? AND status = ?",
        "ORDER BY attempt_no, attempt_id",
    )
)

ABANDON_NODE_ATTEMPTS = " ".join(
    (
        "UPDATE node_attempts",
        "SET status = ?, ended_at_epoch_ms = ?, failure_reason = ?",
        "WHERE node_id = ? AND status = ?",
    )
)

__all__ = [
    "ABANDON_NODE_ATTEMPTS",
    "CANCEL_NODE_IF_VERSION",
    "SELECT_RUNNING_ATTEMPTS",
]
