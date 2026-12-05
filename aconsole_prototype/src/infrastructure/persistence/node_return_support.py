"""Guards, persistence, and receipt helpers for the H17 return-to-queue.

The node row moves with one conditional UPDATE guarded by the inspected
version and the previous status. The fence advances while every lease column is
cleared, so a delayed heartbeat or L2 submission no longer matches. Running
attempts are detached as ``abandoned`` with their end time and reason; attempts
that already reached a terminal state keep their history untouched.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn, TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.node_return_sql import (
    ABANDON_NODE_ATTEMPTS,
    RETURN_NODE_IF_VERSION,
    SELECT_RUNNING_ATTEMPTS,
)
from infrastructure.persistence.node_version_ops import (
    current_state,
    node_version_conflict,
)

_RETURNABLE_STATUSES = (NodeStatus.VERIFYING, NodeStatus.FAILED, NodeStatus.BLOCKED)
_ATTEMPT_REASON = "returned_to_queue"


def require_returnable(node: PlanNode) -> None:
    """Refuse a status outside the FSM or a node with no attempt budget left."""
    if node.status not in _RETURNABLE_STATUSES:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Cannot return node from {node.status.value}",
            hint="Only a verifying, failed, or blocked node can return to the queue",
            details={
                "check": "status",
                "node_id": node.node_id,
                "status": node.status.value,
            },
        )
    if node.attempts_used >= node.max_attempts:
        raise AconsoleError(
            code=ErrorCode.ATTEMPTS_EXHAUSTED,
            category=ErrorCategory.DOMAIN,
            message=f"Node '{node.node_key}' exhausted {node.max_attempts} attempts",
            hint="Use acceptCommit (accepted) or replaceNode (superseded)",
            details={
                "check": "attempts",
                "node_id": node.node_id,
                "attempts_used": node.attempts_used,
                "max_attempts": node.max_attempts,
            },
        )


def persist_return(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    expected_status: NodeStatus,
    stamp: int,
) -> None:
    """Move the node row with version and previous-status predicates."""
    cursor = connection.execute(
        RETURN_NODE_IF_VERSION,
        (
            node.status.value,
            node.fence,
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
        message=f"Node '{node.node_key}' left the returnable status before commit",
        hint="Reload the node and return only its current state",
        details={"check": "status", "node_id": node.node_id},
    )


def detach_running_attempts(
    connection: sqlite3.Connection,
    node: PlanNode,
    stamp: int,
) -> tuple[str, ...]:
    """Move every running attempt of ``node`` to ``abandoned`` and keep the rest."""
    cursor = connection.execute(
        SELECT_RUNNING_ATTEMPTS,
        (node.node_id, AttemptStatus.RUNNING.value),
    )
    try:
        raw: list[object] = list(cursor.fetchall())
    finally:
        cursor.close()
    attempt_ids = _attempt_ids(raw)
    if not attempt_ids:
        return ()
    update = connection.execute(
        ABANDON_NODE_ATTEMPTS,
        (
            AttemptStatus.ABANDONED.value,
            stamp,
            _ATTEMPT_REASON,
            node.node_id,
            AttemptStatus.RUNNING.value,
        ),
    )
    try:
        affected = update.rowcount
    finally:
        update.close()
    if affected != len(attempt_ids):
        raise sqlite3.IntegrityError(
            f"node '{node.node_id}' attempts changed during return to queue",
        )
    return attempt_ids


def role_forbidden() -> NoReturn:
    """Refuse a direct non-HUMAN writer call."""
    raise AconsoleError(
        code=ErrorCode.ROLE_FORBIDDEN,
        category=ErrorCategory.SECURITY,
        message="Only HUMAN operator can return a node to the queue",
        details={"check": "actor"},
    )


def _attempt_ids(raw: list[object]) -> tuple[str, ...]:
    result: list[str] = []
    for row in raw:
        if not _is_row(row) or len(row) != 1:
            raise sqlite3.IntegrityError("running attempt row has an unexpected shape")
        value = row[0]
        if not isinstance(value, str) or not value:
            raise sqlite3.IntegrityError("running attempt_id must be non-empty text")
        result.append(value)
    return tuple(result)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = [
    "detach_running_attempts",
    "persist_return",
    "require_returnable",
    "role_forbidden",
]
