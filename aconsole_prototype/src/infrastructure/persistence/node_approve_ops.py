"""Commit one H19 verification approval inside the writer transaction.

The node is resolved inside the caller's project after the writer opened
``BEGIN IMMEDIATE``. Only a VERIFYING node may be approved, and only by a HUMAN
actor. The current attempt is the attempt numbered by ``attempts_used``. The
receipt must resolve through that attempt, be a passing Tier 2 Gate Blast
receipt, carry the expected state hash, and belong to the current attempt.
The domain transition is followed by one conditional UPDATE guarded by the
inspected version and the previous VERIFYING status.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.approve_verifying_dto import NodeSnapshot
from domain.enums.domain_enums import ActorRole
from infrastructure.persistence.node_approve_dto import (
    load_current_attempt,
    load_scoped_node,
    load_scoped_receipt,
)
from infrastructure.persistence.node_approve_snapshot import snapshot
from infrastructure.persistence.node_approve_support import (
    persist_approve,
    require_receipt,
    require_verifying,
    role_forbidden,
)
from infrastructure.persistence.plan_validation import now_ms


def approve_verifying(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    receipt_id: str,
    expected_hash: str,
    actor: ActorRole,
) -> NodeSnapshot:
    """Approve one VERIFYING node with its matching passing receipt."""
    if actor is not ActorRole.HUMAN:
        role_forbidden()
    node = load_scoped_node(connection, project_id, node_id)
    require_verifying(node)
    current = load_current_attempt(connection, node)
    receipt = load_scoped_receipt(connection, project_id, node, receipt_id)
    require_receipt(receipt, current, expected_hash)

    stamp = now_ms()
    previous_status = node.status
    expected_version = node.version
    node.approve_verifying(actor)
    node.updated_at_epoch_ms = stamp
    persist_approve(connection, node, expected_version, previous_status, stamp)
    node.version = expected_version + 1
    return snapshot(node, previous_status, receipt, expected_hash)


__all__ = ["approve_verifying"]
