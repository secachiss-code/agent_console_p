"""SQL used by the H22 idempotent plan inbox writer."""

from __future__ import annotations

SELECT_NODE = " ".join(
    (
        "SELECT nodes.plan_id, nodes.node_key, nodes.status",
        "FROM plan_nodes AS nodes",
        "JOIN plan_topologies AS plans ON plans.plan_id = nodes.plan_id",
        "WHERE nodes.node_id = ? AND plans.project_id = ?",
    )
)

SELECT_ATTEMPT = " ".join(
    (
        "SELECT node_id, attempt_no, status FROM node_attempts",
        "WHERE attempt_id = ?",
    )
)

SELECT_INBOX = " ".join(
    (
        "SELECT inbox_id, plan_id, node_id, kind, message, resolved,",
        "created_at_epoch_ms FROM plan_inbox WHERE inbox_id = ?",
    )
)

INSERT_INBOX = " ".join(
    (
        "INSERT INTO plan_inbox (",
        "inbox_id, plan_id, node_id, kind, message, resolved,",
        "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, 0, ?)",
        "ON CONFLICT(inbox_id) DO NOTHING",
    )
)

__all__ = ["INSERT_INBOX", "SELECT_ATTEMPT", "SELECT_INBOX", "SELECT_NODE"]
