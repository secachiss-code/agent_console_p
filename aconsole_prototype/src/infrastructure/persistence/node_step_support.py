"""Shared attempt, scope, and lease checks for the H20/H21 step commands.

The begin and reset paths read the same committed attempt chain, resolve the
node through the same project scope, and refuse the same non-current or
non-live states. Keeping those checks together guarantees that a reset can
never accept a step that a subsequent begin would reject.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from application.context.step_context_shaper import LeaseSnapshot
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.node_attempt import NodeAttempt
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.node_sql import SELECT_NODE_PLAN_SCOPE
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_repository import load_plan

ACTIVE_NODE_STATUSES = (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING)


def scoped_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
) -> PlanNode:
    """Return one node that belongs to the published project scope."""
    row = one(connection, SELECT_NODE_PLAN_SCOPE, (node_id, project_id))
    if row is None:
        missing("plan node", node_id, "node_scope")
    plan_id = text(row[0], "plan_id")
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        missing("plan", plan_id, "plan_scope")
    node = plan.by_id(node_id)
    if node is None:
        missing("plan node", node_id, "node_scope")
    return node


def require_current_attempt(attempt: NodeAttempt, node: PlanNode) -> None:
    """Refuse a non-running or superseded attempt before its cursor is served."""
    if attempt.status != AttemptStatus.RUNNING:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Attempt '{attempt.attempt_id}' is not running",
            hint="Open the current attempt before asking for its L2 cursor",
            details={
                "check": "attempt_status",
                "attempt_id": attempt.attempt_id,
                "status": attempt.status.value,
            },
        )
    if attempt.attempt_no != node.attempts_used:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=(f"Attempt '{attempt.attempt_id}' is not current for node '{node.node_key}'"),
            hint="Use the attempt created for the live claim",
            details={
                "check": "current_attempt",
                "attempt_id": attempt.attempt_id,
                "attempt_no": attempt.attempt_no,
                "attempts_used": node.attempts_used,
            },
        )


def live_lease(
    attempt: NodeAttempt,
    node: PlanNode,
    fence: int,
    tab_id: str | None,
    boot_id: str | None,
    now: float,
) -> LeaseSnapshot:
    """Check the stored owner, fence, and expiry of the execution lease."""
    if node.status not in ACTIVE_NODE_STATUSES:
        lease_error(node, "status", "Node has no active lease", now)
    if fence != node.fence:
        lease_error(
            node,
            "fence",
            f"Stale fence token: expected {node.fence}, got {fence}",
            now,
            ErrorCode.LEASE_STALE_FENCE,
            fence,
        )
    if node.lease_id is None or node.lease_tab_id != tab_id:
        lease_error(node, "owner", "Lease is not held by this caller", now, received=tab_id)
    if node.lease_boot_id != boot_id:
        lease_error(node, "boot", "Lease is not held by this caller", now, received=boot_id)
    if now >= node.lease_expires_at:
        lease_error(node, "expiry", "Node lease expired", now)
    return LeaseSnapshot(
        lease_id=node.lease_id,
        attempt_id=attempt.attempt_id,
        fence=node.fence,
        revision=node.version,
        expires_at_epoch_ms=int(round(node.lease_expires_at * 1000.0)),
        cursor=len(attempt.blocks),
    )


def lease_error(
    node: PlanNode,
    check: str,
    message: str,
    now: float,
    code: ErrorCode = ErrorCode.LEASE_EXPIRED,
    received: object = None,
) -> NoReturn:
    """Raise one typed lease refusal with the diagnosed field."""
    raise AconsoleError(
        code=code,
        category=ErrorCategory.SECURITY,
        message=message,
        hint="Reload the node and open only its current live lease",
        details={
            "check": check,
            "node_id": node.node_id,
            "status": node.status.value,
            "lease_expires_at": node.lease_expires_at,
            "now": now,
            "received": received,
        },
    )


def missing(kind: str, identifier: str, check: str) -> NoReturn:
    """Raise the canonical missing-scope refusal."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"{kind} '{identifier}' was not found in this project",
        details={"check": check, check: identifier},
    )


def text(value: object, field: str) -> str:
    """Return a required non-empty text column."""
    if not isinstance(value, str) or not value:
        raise sqlite3.IntegrityError(f"{field} must be non-empty text")
    return value


__all__ = [
    "ACTIVE_NODE_STATUSES",
    "lease_error",
    "live_lease",
    "missing",
    "require_current_attempt",
    "scoped_node",
    "text",
]
