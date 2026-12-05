"""Commit one L2 block for the current attempt inside the writer transaction.

The replay row is read before the cursor, attempt, boot, fence, and lease
checks, so an identical request still returns its first receipt after a restart.
A new request records the next cursor block and lets D20 insert it with the
replay row in one transaction.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import NoReturn

from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.node_attempt import NodeAttempt
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus, NodeStatus
from infrastructure.persistence.attempt_repository import (
    StepReceipt,
    append_step,
    decode_receipt,
    load_step_replay,
    read_attempt,
    request_conflict,
)
from infrastructure.persistence.node_sql import SELECT_NODE_PLAN_SCOPE
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_repository import load_plan

_ACTIVE_NODE_STATUSES = (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING)


def submit_node_step(
    connection: sqlite3.Connection,
    project_id: str,
    attempt_id: str,
    fence: int,
    request_id: str,
    request_digest: str,
    submission: StepSubmission,
    tab_id: str,
    boot_id: str | None,
    now: float,
) -> StepReceipt:
    """Return the stored receipt or append exactly one next L2 block."""
    replay = load_step_replay(connection, attempt_id, request_id)
    if replay is not None:
        if replay.request_digest != request_digest:
            request_conflict(request_id)
        return replace(decode_receipt(replay), replayed=True)

    attempt = read_attempt(connection, attempt_id)
    if attempt is None:
        _attempt_missing(attempt_id)
    node = _current_node(connection, project_id, attempt)
    _require_current_attempt(attempt, node)
    _require_live_lease(node, fence, tab_id, boot_id, now)
    block = attempt.record_step(
        submission.step,
        submission.delta_sha256,
        submission.receipt_hash,
    )
    return append_step(
        connection,
        attempt_id,
        request_id,
        request_digest,
        block,
    )


def _current_node(
    connection: sqlite3.Connection, project_id: str, attempt: NodeAttempt
) -> PlanNode:
    row = one(connection, SELECT_NODE_PLAN_SCOPE, (attempt.node_id, project_id))
    if row is None:
        _node_missing(attempt.node_id)
    plan_id = _text(row[0], "plan_id")
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        _plan_missing(plan_id)
    node = plan.by_id(attempt.node_id)
    if node is None:
        _node_missing(attempt.node_id)
    return node


def _require_current_attempt(attempt: NodeAttempt, node: PlanNode) -> None:
    if attempt.status != AttemptStatus.RUNNING:
        raise AconsoleError(
            code=ErrorCode.NODE_TRANSITION_INVALID,
            category=ErrorCategory.DOMAIN,
            message=f"Attempt '{attempt.attempt_id}' is not running",
            hint="Open the current attempt before submitting another L2 step",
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


def _require_live_lease(
    node: PlanNode, fence: int, tab_id: str, boot_id: str | None, now: float
) -> None:
    if node.status not in _ACTIVE_NODE_STATUSES:
        raise _lease_error(node, "status", "Node has no active lease", now)
    if fence != node.fence:
        raise _lease_error(
            node,
            "fence",
            f"Stale fence token: expected {node.fence}, got {fence}",
            now,
            ErrorCode.LEASE_STALE_FENCE,
            fence,
        )
    if node.lease_id is None or node.lease_tab_id != tab_id:
        raise _lease_error(node, "owner", "Lease is not held by this caller", now, received=tab_id)
    if node.lease_boot_id != boot_id:
        raise _lease_error(node, "boot", "Lease is not held by this caller", now, received=boot_id)
    if now >= node.lease_expires_at:
        raise _lease_error(node, "expiry", "Node lease expired", now)


def _lease_error(
    node: PlanNode,
    check: str,
    message: str,
    now: float,
    code: ErrorCode = ErrorCode.LEASE_EXPIRED,
    received: object = None,
) -> AconsoleError:
    return AconsoleError(
        code=code,
        category=ErrorCategory.SECURITY,
        message=message,
        hint="Reload the node and submit only on its current live lease",
        details={
            "check": check,
            "node_id": node.node_id,
            "status": node.status.value,
            "lease_expires_at": node.lease_expires_at,
            "now": now,
            "received": received,
        },
    )


def _attempt_missing(attempt_id: str) -> NoReturn:
    _missing("attempt", attempt_id, "attempt_id")


def _node_missing(node_id: str) -> NoReturn:
    _missing("plan node", node_id, "node_scope")


def _plan_missing(plan_id: str) -> NoReturn:
    _missing("plan", plan_id, "plan_scope")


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


__all__ = ["submit_node_step"]
