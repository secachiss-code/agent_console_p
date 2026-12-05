"""Commit one H17 return-to-queue transition inside the writer transaction.

The node is resolved inside the caller's project after the writer opened
``BEGIN IMMEDIATE``. Only a verifying, failed, or blocked node with attempt
budget left may return, and only by a HUMAN actor at the exact inspected
version. The domain transition runs first; then every running attempt is
detached as abandoned, the lease columns are cleared, and the fence advances so
the previous execution right cannot heartbeat or submit again. The node UPDATE
is conditional on the inspected version and previous status.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.return_node_to_queue_dto import NodeSnapshot
from domain.enums.domain_enums import ActorRole
from infrastructure.persistence.node_recovery_support import load_node
from infrastructure.persistence.node_return_receipt import snapshot
from infrastructure.persistence.node_return_support import (
    detach_running_attempts,
    persist_return,
    require_returnable,
    role_forbidden,
)
from infrastructure.persistence.node_version_ops import (
    node_version_conflict,
    required_version,
)
from infrastructure.persistence.plan_validation import now_ms


def return_node_to_queue(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    expected_version: int,
    actor: ActorRole,
) -> NodeSnapshot:
    """Return one eligible node to PENDING and revoke its live execution right."""
    if actor is not ActorRole.HUMAN:
        role_forbidden()
    expected = required_version(expected_version, "expected_version")
    plan, node = load_node(connection, project_id, node_id)
    if node.version != expected:
        node_version_conflict(node.node_id, expected, node.version)
    require_returnable(node)

    stamp = now_ms()
    previous_fence = node.fence
    previous_status = node.status
    node.return_to_queue(actor)
    released = detach_running_attempts(connection, node, stamp)
    node.fence = previous_fence + 1
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0
    node.updated_at_epoch_ms = stamp
    persist_return(connection, node, expected, previous_status, stamp)
    node.version = expected + 1
    return snapshot(plan, node, previous_fence, released)


__all__ = ["return_node_to_queue"]
