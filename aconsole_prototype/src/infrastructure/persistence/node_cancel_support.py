"""Guards, persistence, and attempt helpers for the H18 cancellation.

The node row moves with one conditional UPDATE guarded by the inspected
version, previous status, and previous fence. The fence advances while every
lease column is cleared, so a delayed heartbeat or L2 submission no longer
matches. Running attempts are detached as ``abandoned`` with their end time and
reason; attempts that already reached a terminal state keep their history
untouched.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn, TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.node_cancel_sql import (
    ABANDON_NODE_ATTEMPTS,
    CANCEL_NODE_IF_VERSION,
    SELECT_RUNNING_ATTEMPTS,
)
from infrastructure.persistence.node_version_ops import (
    current_state,
    node_version_conflict,
)

_TERMINAL_STATUSES = (
    NodeStatus.DONE,
    NodeStatus.ACCEPTED,
    NodeStatus.SUPERSEDED,
    NodeStatus.CANCELLED,
)
_ATTEMPT_REASON = "node_cancelled"


def require_cancellable(node: PlanNode) -> None:
    """Refuse a node that already reached a terminal state."""
    if node.status not in _TERMINAL_STATUSES:
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Cannot cancel terminal node in status '{node.status.value}'",
        hint="Cancellation never resumes a done, accepted, superseded, or cancelled node",
        details={
            "check": "status",
            "node_id": node.node_id,
            "status": node.status.value,
        },
    )


def persist_cancel(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    expected_status: NodeStatus,
    expected_fence: int,
    stamp: int,
) -> None:
    """Move the node row with version, status, and fence predicates."""
    cursor = connection.execute(
        CANCEL_NODE_IF_VERSION,
        (
            node.status.value,
            node.fence,
            stamp,
            node.node_id,
            node.plan_id,
            expected_version,
            expected_status.value,
            expected_fence,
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
        message=f"Node '{node.node_key}' left the cancellable status before commit",
        hint="Reload the node and cancel only its current state",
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
            f"node '{node.node_id}' attempts changed during cancellation",
        )
    return attempt_ids


def role_forbidden() -> NoReturn:
    """Refuse a direct non-HUMAN writer call."""
    raise AconsoleError(
        code=ErrorCode.ROLE_FORBIDDEN,
        category=ErrorCategory.SECURITY,
        message="Only HUMAN operator can cancel a node",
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
    "persist_cancel",
    "require_cancellable",
    "role_forbidden",
]
