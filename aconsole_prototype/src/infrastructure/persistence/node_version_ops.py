"""Validated inputs and the one conditional statement used by D19.

The helpers stay separate from the public repository so the transaction
boundary and the row predicate each remain small. ``apply_version_update``
requires an already open writer transaction and returns the number of rows
the single UPDATE changed.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.node_sql import (
    SELECT_NODE_VERSION,
    SELECT_PLAN_SCOPE,
    UPDATE_NODE_IF_VERSION,
    UPDATE_NODE_IF_VERSION_AND_FENCE,
)
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_validation import integer, now_ms


def apply_version_update(
    conn: sqlite3.Connection,
    project_id: str,
    node: PlanNode,
    expected_version: int,
    expected_fence: int | None,
) -> int:
    """Bind the scoped node and run the conditional UPDATE."""
    project = required_text(project_id, "project_id")
    expected = required_version(expected_version, "expected_version")
    node_id, plan_id = node_identity(node)
    status = node_status(node)
    fence = lease_fence(node, expected_fence)
    require_scope(conn, project, plan_id)
    stamp = now_ms()
    if fence is None:
        parameters: tuple[object, ...] = (status.value, stamp, node_id, plan_id, expected)
        cursor = conn.execute(UPDATE_NODE_IF_VERSION, parameters)
    else:
        parameters = (status.value, stamp, node_id, plan_id, expected, fence)
        cursor = conn.execute(UPDATE_NODE_IF_VERSION_AND_FENCE, parameters)
    try:
        affected = cursor.rowcount
    finally:
        cursor.close()
    return affected if affected > 0 else 0


def current_state(
    conn: sqlite3.Connection,
    node_id: str,
    plan_id: str,
) -> tuple[int, int] | None:
    """Read the stored version and fence for a conflict report."""
    row = one(conn, SELECT_NODE_VERSION, (node_id, plan_id))
    if row is None:
        return None
    return integer(row[0], "version"), integer(row[1], "fence")


def node_version_conflict(
    node_id: str,
    expected_version: int,
    current_version: int | None,
    *,
    expected_fence: int | None = None,
    current_fence: int | None = None,
) -> NoReturn:
    """Raise the canonical optimistic-lock conflict for one node."""
    if current_version is None:
        problem = "node row is missing"
    elif current_version != expected_version:
        problem = f"version mismatch: expected {expected_version}, actual {current_version}"
    else:
        problem = f"fence mismatch: expected {expected_fence}, actual {current_fence}"
    raise AconsoleError(
        code=ErrorCode.NODE_VERSION_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=f"Node '{node_id}' {problem}",
        hint="Reload the node and retry the transition on its current version",
        details={
            "node_id": node_id,
            "expected_version": expected_version,
            "current_version": current_version,
            "expected_fence": expected_fence,
            "current_fence": current_fence,
        },
    )


def node_identity(node: PlanNode) -> tuple[str, str]:
    return (
        required_text(node.node_id, "node_id"),
        required_text(node.plan_id, "plan_id"),
    )


def node_status(node: PlanNode) -> NodeStatus:
    return node.status


def lease_fence(node: PlanNode, expected_fence: int | None) -> int | None:
    """Return ``None`` without a lease, otherwise the previous fence."""
    if node.lease_id is None:
        return None
    if expected_fence is None:
        return required_version(node.fence, "fence")
    return required_version(expected_fence, "expected_fence")


def require_scope(conn: sqlite3.Connection, project_id: str, plan_id: str) -> None:
    if one(conn, SELECT_PLAN_SCOPE, (plan_id, project_id)) is None:
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message="plan node belongs to another project",
            details={"project_id": project_id, "plan_id": plan_id},
        )


def required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise invalid(f"{field} must be a non-empty string")
    return value


def required_version(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise invalid(f"{field} must be a non-negative integer")
    return value


def invalid(message: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
    )


__all__ = [
    "apply_version_update",
    "current_state",
    "invalid",
    "lease_fence",
    "node_identity",
    "node_status",
    "node_version_conflict",
    "require_scope",
    "required_text",
    "required_version",
]
