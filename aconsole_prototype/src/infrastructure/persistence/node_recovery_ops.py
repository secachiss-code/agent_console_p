"""Commit one H06 manual accepted recovery inside the writer transaction.

The node is reloaded after the writer opened ``BEGIN IMMEDIATE``. Only a
``BLOCKED`` or ``FAILED`` node with an exhausted attempt budget may be accepted,
and only by a HUMAN actor. The conditional row update is guarded by the stored
version, so a second writer cannot silently overwrite a changed row. The commit
sets the accepted OID and report reference, leaves every attempt and gate
receipt untouched, and writes the recovery audit under the ``node.accept_commit``
operation in ``operation_replays``. That audit row is the idempotency key for a
repeat and is deliberately separate from ``gate_receipts``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

from application.use_cases.recover_node_dto import RecoveryReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import ActorRole, NodeStatus
from infrastructure.persistence.node_recovery_audit import (
    decode_outcome,
    encode_outcome,
    request_digest,
    scope_key,
)
from infrastructure.persistence.node_recovery_support import (
    evidence,
    evidence_conflict,
    load_node,
    receipt,
    require_eligible,
    role_forbidden,
    same_evidence,
)
from infrastructure.persistence.node_sql import UPDATE_NODE_ACCEPT_IF_VERSION
from infrastructure.persistence.node_version_ops import (
    current_state,
    node_version_conflict,
)
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.replay_store import insert_replay, load_replay

_OPERATION = "node.accept_commit"
_REQUEST_ID = "accept_commit"


def accept_node_commit(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    commit_oid: str,
    report_ref: str,
    actor: ActorRole,
) -> RecoveryReceipt:
    """Accept one exhausted node or return its committed recovery receipt."""
    if actor != ActorRole.HUMAN:
        role_forbidden()
    digest = request_digest(project_id, node_id, commit_oid, report_ref)
    scope = scope_key(project_id, node_id)
    record = load_replay(connection, _OPERATION, scope, _REQUEST_ID)
    if record is not None:
        if record.request_digest != digest:
            evidence_conflict(node_id)
        return replace(decode_outcome(record), replayed=True)

    plan, node = load_node(connection, project_id, node_id)
    if node.status is NodeStatus.ACCEPTED:
        if same_evidence(node, commit_oid, report_ref):
            return receipt(plan, node, node.updated_at_epoch_ms, replayed=True)
        evidence_conflict(node_id)

    require_eligible(node)
    node.accept_commit(actor, commit_oid, report_ref)
    stamp = now_ms()
    expected_version = node.version
    persist_accept(connection, node, expected_version, stamp)
    node.version = expected_version + 1
    node.updated_at_epoch_ms = stamp
    committed = receipt(plan, node, stamp)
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


def persist_accept(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    stamp: int,
) -> None:
    """Move the stored row with its previous version and eligible status."""
    oid, report_ref = evidence(node)
    cursor = connection.execute(
        UPDATE_NODE_ACCEPT_IF_VERSION,
        (
            node.status.value,
            oid,
            report_ref,
            stamp,
            node.node_id,
            node.plan_id,
            expected_version,
        ),
    )
    try:
        affected = cursor.rowcount
    finally:
        cursor.close()
    if affected == 1:
        return
    current = current_state(connection, node.node_id, node.plan_id)
    if current is None or current[0] != expected_version:
        node_version_conflict(
            node.node_id,
            expected_version,
            None if current is None else current[0],
        )
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Node '{node.node_key}' left the eligible status before acceptance",
        hint="Reload the node and recover only its current state",
        details={"check": "status", "node_id": node.node_id},
    )


__all__ = ["accept_node_commit"]
