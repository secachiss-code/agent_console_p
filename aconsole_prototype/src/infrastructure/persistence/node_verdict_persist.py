"""Conditional row persistence for one H25 verdict application."""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.node_verdict_load import AttemptRow
from infrastructure.persistence.node_verdict_sql import UPDATE_ATTEMPT, UPDATE_NODE
from infrastructure.persistence.node_version_ops import (
    current_state,
    node_version_conflict,
)


def persist_node(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    previous_status: NodeStatus,
    stamp: int,
) -> None:
    """Move the node with version, previous-status, and fence predicates."""
    cursor = connection.execute(
        UPDATE_NODE,
        (
            node.status.value,
            int(round(node.lease_expires_at * 1000.0)),
            stamp,
            node.node_id,
            node.plan_id,
            expected_version,
            previous_status.value,
            node.fence,
        ),
    )
    try:
        affected = cursor.rowcount
    finally:
        cursor.close()
    if affected == 1:
        node.version = expected_version + 1
        return
    current = current_state(connection, node.node_id, node.plan_id)
    if current is None or current[0] != expected_version:
        node_version_conflict(
            node.node_id,
            expected_version,
            None if current is None else current[0],
        )
    _left_status(node.node_key, node.node_id)


def persist_attempt(
    connection: sqlite3.Connection,
    attempt: AttemptRow,
    passed: bool,
    verified_oid: str,
    stamp: int,
) -> None:
    """Close the current attempt and store the verified OID as its checkpoint."""
    status = AttemptStatus.PASSED if passed else AttemptStatus.FAILED
    failure = None if passed else "gate_verdict_failed"
    checkpoint = verified_oid if passed else None
    cursor = connection.execute(
        UPDATE_ATTEMPT,
        (
            status.value,
            stamp,
            failure,
            checkpoint,
            attempt.attempt_id,
            attempt.node_id,
            attempt.attempt_no,
        ),
    )
    try:
        affected = cursor.rowcount
    finally:
        cursor.close()
    if affected == 1:
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Attempt '{attempt.attempt_id}' left running before commit",
        hint="Reload the attempt and apply the receipt only to its live row",
        details={
            "check": "attempt_status",
            "attempt_id": attempt.attempt_id,
            "status": attempt.status.value,
        },
    )


def _left_status(node_key: str, node_id: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Node '{node_key}' left its verdict status before commit",
        hint="Reload the node and apply the receipt to its current attempt",
        details={"check": "status", "node_id": node_id},
    )


__all__ = ["persist_attempt", "persist_node"]
