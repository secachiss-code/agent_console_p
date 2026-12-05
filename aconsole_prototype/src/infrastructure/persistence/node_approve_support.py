"""Guards and persistence for the H19 verification approval.

The receipt must be passed, carry the expected state hash, belong to the
current attempt, and be a Tier 2 Gate Blast receipt. The node UPDATE repeats
the VERIFYING predicate and the inspected version, so only one writer commits
the transition.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.node_approve_dto import CurrentAttempt, ScopedReceipt
from infrastructure.persistence.node_approve_sql import APPROVE_NODE_IF_VERSION
from infrastructure.persistence.node_version_ops import (
    current_state,
    node_version_conflict,
)

_BLAST_TIER = 2


def require_verifying(node: PlanNode) -> None:
    """Refuse every status except VERIFYING before any receipt is trusted."""
    if node.status is NodeStatus.VERIFYING:
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Cannot approve node in status '{node.status.value}'",
        hint="Only a VERIFYING node can be approved with a gate receipt",
        details={
            "check": "status",
            "node_id": node.node_id,
            "status": node.status.value,
        },
    )


def require_receipt(
    receipt: ScopedReceipt,
    current: CurrentAttempt,
    expected_hash: str,
) -> None:
    """Require a passing receipt for this hash, profile, and current attempt."""
    if not receipt.passed:
        _refuse(
            "passed",
            f"Gate receipt '{receipt.receipt_id}' is not a passing receipt",
            receipt=receipt,
        )
    if receipt.state_hash != expected_hash:
        _refuse(
            "state_hash",
            f"Gate receipt '{receipt.receipt_id}' does not match the expected state",
            receipt=receipt,
            expected_hash=expected_hash,
        )
    if receipt.attempt_id != current.attempt_id:
        _refuse(
            "attempt",
            f"Gate receipt '{receipt.receipt_id}' belongs to an earlier attempt",
            receipt=receipt,
            current_attempt_id=current.attempt_id,
        )
    if receipt.tier != _BLAST_TIER:
        _refuse(
            "profile",
            f"Gate receipt '{receipt.receipt_id}' is not a Tier 2 Gate Blast receipt",
            receipt=receipt,
            expected_tier=_BLAST_TIER,
        )


def persist_approve(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    expected_status: NodeStatus,
    stamp: int,
) -> None:
    """Move the node row with version and previous-status predicates."""
    cursor = connection.execute(
        APPROVE_NODE_IF_VERSION,
        (
            node.status.value,
            stamp,
            node.node_id,
            node.plan_id,
            expected_version,
            expected_status.value,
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
        message=f"Node '{node.node_key}' left VERIFYING before approval committed",
        hint="Reload the node and approve only its current state",
        details={"check": "status", "node_id": node.node_id},
    )


def role_forbidden() -> NoReturn:
    """Refuse a direct non-HUMAN writer call."""
    raise AconsoleError(
        code=ErrorCode.ROLE_FORBIDDEN,
        category=ErrorCategory.SECURITY,
        message="Only HUMAN operator can approve a VERIFYING node",
        details={"check": "actor"},
    )


def _refuse(
    check: str,
    message: str,
    *,
    receipt: ScopedReceipt,
    **details: object,
) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.GATE_VERIFICATION_FAILED,
        category=ErrorCategory.DOMAIN,
        message=message,
        hint="Submit the passing receipt issued for the current attempt and state",
        details={
            "check": check,
            "receipt_id": receipt.receipt_id,
            "receipt_attempt_id": receipt.attempt_id,
            "receipt_state_hash": receipt.state_hash,
            "receipt_tier": receipt.tier,
            **details,
        },
    )


__all__ = [
    "persist_approve",
    "require_receipt",
    "require_verifying",
    "role_forbidden",
]
