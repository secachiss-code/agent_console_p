"""Read one live L2 open step inside the project writer (H20).

The attempt chain is rebuilt by D20, the node is resolved through the project
scope, and the live lease is checked against the same fence, tab, boot, and
expiry that a submit would require. The cursor is derived from committed
blocks, so a restart can never serve a stale step. Nothing is written here.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from application.context.step_context_shaper import LeaseSnapshot
from application.use_cases.begin_node_step_dto import OpenStep
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.node_attempt import NodeAttempt
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.attempt_repository import read_attempt
from infrastructure.persistence.node_sql import SELECT_NODE_PLAN_SCOPE
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_repository import load_plan

_ACTIVE_NODE_STATUSES = (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING)


def open_node_step(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    attempt_id: str,
    fence: int,
    tab_id: str,
    boot_id: str | None,
    now: float,
) -> OpenStep:
    """Return the current cursor and scoped snapshot, or raise a typed refusal."""
    attempt = read_attempt(connection, attempt_id)
    if attempt is None:
        _missing("attempt", attempt_id, "attempt_id")
    node = _scoped_node(connection, project_id, node_id)
    if attempt.node_id != node.node_id:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"attempt '{attempt_id}' belongs to another node",
            details={
                "check": "attempt_scope",
                "attempt_id": attempt_id,
                "attempt_node_id": attempt.node_id,
                "node_id": node.node_id,
            },
        )
    _require_current_attempt(attempt, node)
    lease = _live_lease(attempt, node, fence, tab_id, boot_id, now)
    return OpenStep(
        project_id=project_id,
        plan_id=node.plan_id,
        node_id=node.node_id,
        node_key=node.node_key,
        attempt_id=attempt.attempt_id,
        attempt_no=attempt.attempt_no,
        max_attempts=node.max_attempts,
        cursor=attempt.get_cursor(),
        next_seq=len(attempt.blocks) + 1,
        revision=node.version,
        lease=lease,
        scope=node.paths,
        title=node.title,
        description=node.description,
        invariants="" if node.invariants is None else node.invariants,
        contract_sha256=attempt.contract_sha256,
    )


def _scoped_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
) -> PlanNode:
    row = one(connection, SELECT_NODE_PLAN_SCOPE, (node_id, project_id))
    if row is None:
        _missing("plan node", node_id, "node_scope")
    plan_id = _text(row[0], "plan_id")
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        _missing("plan", plan_id, "plan_scope")
    node = plan.by_id(node_id)
    if node is None:
        _missing("plan node", node_id, "node_scope")
    return node


def _require_current_attempt(attempt: NodeAttempt, node: PlanNode) -> None:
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


def _live_lease(
    attempt: NodeAttempt,
    node: PlanNode,
    fence: int,
    tab_id: str,
    boot_id: str | None,
    now: float,
) -> LeaseSnapshot:
    if node.status not in _ACTIVE_NODE_STATUSES:
        _lease_error(node, "status", "Node has no active lease", now)
    if fence != node.fence:
        _lease_error(
            node,
            "fence",
            f"Stale fence token: expected {node.fence}, got {fence}",
            now,
            ErrorCode.LEASE_STALE_FENCE,
            fence,
        )
    if node.lease_id is None or node.lease_tab_id != tab_id:
        _lease_error(node, "owner", "Lease is not held by this caller", now, received=tab_id)
    if node.lease_boot_id != boot_id:
        _lease_error(node, "boot", "Lease is not held by this caller", now, received=boot_id)
    if now >= node.lease_expires_at:
        _lease_error(node, "expiry", "Node lease expired", now)
    return LeaseSnapshot(
        lease_id=node.lease_id,
        attempt_id=attempt.attempt_id,
        fence=node.fence,
        revision=node.version,
        expires_at_epoch_ms=int(round(node.lease_expires_at * 1000.0)),
        cursor=len(attempt.blocks),
    )


def _lease_error(
    node: PlanNode,
    check: str,
    message: str,
    now: float,
    code: ErrorCode = ErrorCode.LEASE_EXPIRED,
    received: object = None,
) -> NoReturn:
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


def _missing(kind: str, identifier: str, check: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"{kind} '{identifier}' was not found in this project",
        details={"check": check, check: identifier},
    )


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise sqlite3.IntegrityError(f"{field} must be non-empty text")
    return value


__all__ = ["open_node_step"]
