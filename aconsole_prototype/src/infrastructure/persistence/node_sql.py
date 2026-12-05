"""SQL used by the D19 node version compare-and-set.

The scope read resolves ``plan_id`` inside the project selected by D15 before
any write is bound. The update is one conditional statement. A lease-bound
transition adds the fence predicate; a transition without a lease leaves it
out, as the D19 contract requires. ``version = version + 1`` is the only
version transition, so a stale caller can never move the row.
"""

from __future__ import annotations

SELECT_PLAN_SCOPE = " ".join(
    (
        "SELECT plan_id FROM plan_topologies",
        "WHERE plan_id = ? AND project_id = ?",
    )
)

UPDATE_NODE_IF_VERSION = " ".join(
    (
        "UPDATE plan_nodes",
        "SET status = ?, updated_at_epoch_ms = ?, version = version + 1",
        "WHERE node_id = ? AND plan_id = ? AND version = ?",
    )
)

UPDATE_NODE_IF_VERSION_AND_FENCE = " ".join(
    (
        "UPDATE plan_nodes",
        "SET status = ?, updated_at_epoch_ms = ?, version = version + 1",
        "WHERE node_id = ? AND plan_id = ? AND version = ? AND fence = ?",
    )
)

SELECT_NODE_VERSION = " ".join(
    (
        "SELECT version, fence FROM plan_nodes",
        "WHERE node_id = ? AND plan_id = ?",
    )
)

SELECT_NODE_PLAN_SCOPE = " ".join(
    (
        "SELECT nodes.plan_id FROM plan_nodes AS nodes",
        "JOIN plan_topologies AS plans ON plans.plan_id = nodes.plan_id",
        "WHERE nodes.node_id = ? AND plans.project_id = ?",
    )
)

UPDATE_NODE_CLAIM_IF_VERSION = " ".join(
    (
        "UPDATE plan_nodes SET",
        "status = ?, updated_at_epoch_ms = ?, version = version + 1,",
        "attempts_used = ?, fence = ?, lease_id = ?, lease_tab_id = ?,",
        "lease_boot_id = ?, lease_expires_at_epoch_ms = ?",
        "WHERE node_id = ? AND plan_id = ? AND version = ? AND fence = ?",
    )
)

UPDATE_NODE_HEARTBEAT_IF_VERSION = " ".join(
    (
        "UPDATE plan_nodes SET",
        "updated_at_epoch_ms = ?, version = version + 1,",
        "lease_expires_at_epoch_ms = ?",
        "WHERE node_id = ? AND plan_id = ? AND version = ? AND fence = ?",
        "AND lease_id = ? AND lease_tab_id = ? AND lease_boot_id IS ?",
    )
)

UPDATE_NODE_ACCEPT_IF_VERSION = " ".join(
    (
        "UPDATE plan_nodes SET",
        "status = ?, accepted_commit_oid = ?, accepted_report_ref = ?,",
        "updated_at_epoch_ms = ?, version = version + 1",
        "WHERE node_id = ? AND plan_id = ? AND version = ?",
        "AND status IN ('blocked', 'failed')",
    )
)

__all__ = [
    "SELECT_NODE_PLAN_SCOPE",
    "SELECT_NODE_VERSION",
    "SELECT_PLAN_SCOPE",
    "UPDATE_NODE_ACCEPT_IF_VERSION",
    "UPDATE_NODE_CLAIM_IF_VERSION",
    "UPDATE_NODE_HEARTBEAT_IF_VERSION",
    "UPDATE_NODE_IF_VERSION",
    "UPDATE_NODE_IF_VERSION_AND_FENCE",
]
