"""Scoped attempt and receipt rows for the H19 verification approval.

The current attempt is the attempt numbered by ``attempts_used``. The receipt
read joins through the attempt and plan topology, so a receipt id from another
node or project is indistinguishable from a missing receipt.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from infrastructure.persistence import plan_validation as _pv
from infrastructure.persistence.node_approve_sql import (
    SELECT_CURRENT_ATTEMPT,
    SELECT_SCOPED_NODE,
    SELECT_SCOPED_RECEIPT,
)
from infrastructure.persistence.plan_mappers import row_to_node
from infrastructure.persistence.plan_queries import one


@dataclass(frozen=True, slots=True)
class CurrentAttempt:
    """The node attempt that owns the live verification."""

    attempt_id: str
    attempt_no: int
    status: str


@dataclass(frozen=True, slots=True)
class ScopedReceipt:
    """One gate receipt resolved through this project and this node."""

    receipt_id: str
    attempt_id: str
    node_id: str
    tier: int
    verified_commit_oid: str
    state_hash: str
    passed: bool
    output_log: str
    created_at_epoch_ms: int


def load_scoped_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
) -> PlanNode:
    """Load one node by its indexed id inside this project."""
    row = one(connection, SELECT_SCOPED_NODE, (node_id, project_id))
    if row is None:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"plan node '{node_id}' was not found in this project",
            details={"check": "node_scope", "node_id": node_id},
        )
    return row_to_node(row)


def load_current_attempt(
    connection: sqlite3.Connection,
    node: PlanNode,
) -> CurrentAttempt:
    """Load the attempt numbered by ``node.attempts_used`` or refuse."""
    row = one(
        connection,
        SELECT_CURRENT_ATTEMPT,
        (node.node_id, node.attempts_used),
    )
    if row is None:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Node '{node.node_key}' has no current attempt",
            hint="Claim the node before approving its verification",
            details={
                "check": "current_attempt",
                "node_id": node.node_id,
                "attempts_used": node.attempts_used,
            },
        )
    return _current_attempt(row)


def load_scoped_receipt(
    connection: sqlite3.Connection,
    project_id: str,
    node: PlanNode,
    receipt_id: str,
) -> ScopedReceipt:
    """Load a receipt only when it belongs to this project and this node."""
    row = one(
        connection,
        SELECT_SCOPED_RECEIPT,
        (receipt_id, node.node_id, project_id),
    )
    if row is None:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"Gate receipt '{receipt_id}' was not found for this node",
            details={
                "check": "receipt_scope",
                "receipt_id": receipt_id,
                "node_id": node.node_id,
            },
        )
    return _scoped_receipt(row)


def _current_attempt(row: tuple[object, ...]) -> CurrentAttempt:
    _pv.shape(row, ("attempt_id", "attempt_no", "status"), "node_attempts")
    return CurrentAttempt(
        attempt_id=_pv.required_text(row[0], "attempt_id"),
        attempt_no=_pv.integer(row[1], "attempt_no"),
        status=_pv.required_text(row[2], "status"),
    )


def _scoped_receipt(row: tuple[object, ...]) -> ScopedReceipt:
    _pv.shape(
        row,
        (
            "receipt_id",
            "attempt_id",
            "tier",
            "verified_commit_oid",
            "state_hash",
            "passed",
            "output_log",
            "created_at_epoch_ms",
            "node_id",
        ),
        "gate_receipts",
    )
    return ScopedReceipt(
        receipt_id=_pv.required_text(row[0], "receipt_id"),
        attempt_id=_pv.required_text(row[1], "attempt_id"),
        tier=_pv.integer(row[2], "tier"),
        verified_commit_oid=_pv.required_text(row[3], "verified_commit_oid"),
        state_hash=_pv.required_text(row[4], "state_hash"),
        passed=_pv.flag(row[5], "passed"),
        output_log=_pv.required_text(row[6], "output_log"),
        created_at_epoch_ms=_pv.integer(row[7], "created_at_epoch_ms"),
        node_id=_pv.required_text(row[8], "node_id"),
    )


__all__ = [
    "CurrentAttempt",
    "ScopedReceipt",
    "load_current_attempt",
    "load_scoped_node",
    "load_scoped_receipt",
]
