"""Commit one H18 node cancellation inside the writer transaction.

The node is resolved inside the caller's project after the writer opened
``BEGIN IMMEDIATE``. Only a non-terminal node may be cancelled, and only by a
HUMAN actor at the exact inspected version. The domain transition runs first;
then every running attempt is detached as abandoned, the lease columns are
cleared, and the fence advances so the previous execution right cannot
heartbeat or submit again. The node UPDATE is conditional on the inspected
version, previous status, and previous fence. The audit row is inserted in the
same transaction, so a repeated cancellation reads the first snapshot without
writing a second audit.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.cancel_node_dto import NodeSnapshot
from domain.enums.domain_enums import ActorRole
from infrastructure.persistence.node_cancel_audit import (
    decode_outcome,
    encode_outcome,
    request_digest,
    scope_key,
)
from infrastructure.persistence.node_cancel_snapshot import snapshot
from infrastructure.persistence.node_cancel_support import (
    detach_running_attempts,
    persist_cancel,
    require_cancellable,
    role_forbidden,
)
from infrastructure.persistence.node_recovery_support import load_node
from infrastructure.persistence.node_version_ops import (
    node_version_conflict,
    required_version,
)
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.replay_store import insert_replay, load_replay

_OPERATION = "node.cancel"
_REQUEST_ID = "cancel"


def cancel_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    expected_version: int,
    actor: ActorRole,
) -> NodeSnapshot:
    """Cancel one node and revoke its live execution right or replay the audit."""
    if actor is not ActorRole.HUMAN:
        role_forbidden()
    expected = required_version(expected_version, "expected_version")
    digest = request_digest(project_id, node_id, expected)
    scope = scope_key(project_id, node_id)
    record = load_replay(connection, _OPERATION, scope, _REQUEST_ID)
    if record is not None:
        return decode_outcome(record)

    _plan, node = load_node(connection, project_id, node_id)
    if node.version != expected:
        node_version_conflict(node.node_id, expected, node.version)
    require_cancellable(node)

    stamp = now_ms()
    previous_fence = node.fence
    previous_status = node.status
    node.cancel(actor)
    released = detach_running_attempts(connection, node, stamp)
    node.fence = previous_fence + 1
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0
    node.updated_at_epoch_ms = stamp
    persist_cancel(
        connection,
        node,
        expected,
        previous_status,
        previous_fence,
        stamp,
    )
    node.version = expected + 1
    committed = snapshot(_plan, node, previous_fence, released)
    insert_replay(
        connection,
        _OPERATION,
        scope,
        _REQUEST_ID,
        digest,
        encode_outcome(committed),
        stamp,
    )
    return committed


__all__ = ["cancel_node"]
