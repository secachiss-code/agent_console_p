"""Renew one live lease inside the caller's writer transaction.

The plan is reloaded after the writer opened ``BEGIN IMMEDIATE``, so owner,
boot, fence, status, and expiry checks observe the row that the heartbeat
replaces. Only a live lease owned by the caller is extended; an expired lease
is refused without clearing it, so a late heartbeat cannot revive it. The
conditional UPDATE is guarded by version, fence, and lease identity and advances the row version.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.claim_node import LeaseReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.node_sql import (
    SELECT_NODE_PLAN_SCOPE,
    UPDATE_NODE_HEARTBEAT_IF_VERSION,
)
from infrastructure.persistence.node_version_ops import (
    current_state,
    node_version_conflict,
    required_text,
    required_version,
)
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_repository import load_plan
from infrastructure.persistence.plan_validation import now_ms

_LEASE_TTL_SECONDS = 900.0
_ACTIVE_NODE_STATUSES: tuple[NodeStatus, ...] = (
    NodeStatus.IN_PROGRESS,
    NodeStatus.VERIFYING,
)


def compare_and_set_heartbeat(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    fence: int,
    tab_id: str,
    boot_id: str | None,
    now: float,
) -> LeaseReceipt:
    """Extend one live lease or raise a typed refusal without changing the row."""
    safe_node_id = required_text(node_id, "node_id")
    safe_fence = required_version(fence, "fence")
    plan_id = _plan_id_for_node(connection, project_id, safe_node_id)
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        raise _missing("plan", plan_id)
    node = plan.by_id(safe_node_id)
    if node is None:
        raise _missing("plan node", safe_node_id)

    _assert_owned_live_lease(node, safe_fence, required_text(tab_id, "tab_id"), boot_id, now)
    node.assert_active_lease(safe_fence, now)
    node.heartbeat(safe_fence, _LEASE_TTL_SECONDS, now_s=now)

    stamp = now_ms()
    expected_version = node.version
    _persist_heartbeat(connection, node, expected_version, safe_fence, stamp)
    node.version = expected_version + 1
    node.updated_at_epoch_ms = stamp
    return _receipt(plan, node)


def _assert_owned_live_lease(
    node: PlanNode,
    fence: int,
    tab_id: str,
    boot_id: str | None,
    now: float,
) -> None:
    """Recheck the lease identity and its inclusive expiry boundary."""
    if node.status not in _ACTIVE_NODE_STATUSES:
        raise _refusal(node, "status", "Node has no active lease", now)
    if fence != node.fence:
        raise _refusal(
            node,
            "fence",
            f"Stale fence token: expected {node.fence}, got {fence}",
            now,
            ErrorCode.LEASE_STALE_FENCE,
            fence,
        )
    if node.lease_id is None or node.lease_tab_id != tab_id:
        raise _refusal(node, "owner", "Lease is not held by this caller", now, received=tab_id)
    if node.lease_boot_id != boot_id:
        raise _refusal(node, "boot", "Lease is not held by this caller", now, received=boot_id)
    if now >= node.lease_expires_at:
        raise _refusal(node, "expiry", "Node lease expired", now)


def _refusal(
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
        hint="Reload the node and heartbeat only its current live lease",
        details={
            "check": check,
            "node_id": node.node_id,
            "status": node.status.value,
            "lease_expires_at": node.lease_expires_at,
            "now": now,
            "received": received,
        },
    )


def _persist_heartbeat(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    expected_fence: int,
    stamp: int,
) -> None:
    """Move the row with the previous version, fence, and lease identity."""
    cursor = connection.execute(
        UPDATE_NODE_HEARTBEAT_IF_VERSION,
        (
            stamp,
            int(round(node.lease_expires_at * 1000.0)),
            node.node_id,
            node.plan_id,
            expected_version,
            expected_fence,
            node.lease_id,
            node.lease_tab_id,
            node.lease_boot_id,
        ),
    )
    try:
        affected = cursor.rowcount
    finally:
        cursor.close()
    if affected == 1:
        return
    current = current_state(connection, node.node_id, node.plan_id)
    node_version_conflict(
        node.node_id,
        expected_version,
        None if current is None else current[0],
        expected_fence=expected_fence,
        current_fence=None if current is None else current[1],
    )


def _receipt(plan: PlanAggregate, node: PlanNode) -> LeaseReceipt:
    return LeaseReceipt(
        node_id=node.node_id,
        plan_id=plan.plan_id,
        node_key=node.node_key,
        lease_id=node.lease_id or "",
        fence=node.fence,
        tab_id=node.lease_tab_id or "",
        boot_id=node.lease_boot_id,
        expires_at=node.lease_expires_at,
        attempts_used=node.attempts_used,
        status=node.status,
        version=node.version,
    )


def _plan_id_for_node(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
) -> str:
    row = one(connection, SELECT_NODE_PLAN_SCOPE, (node_id, project_id))
    if row is None:
        raise _missing("plan node", node_id)
    return required_text(row[0], "plan_id")


def _missing(kind: str, identifier: str) -> AconsoleError:
    check = "plan_scope" if kind == "plan" else "node_scope"
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"{kind} '{identifier}' was not found in this project",
        details={"check": check, kind.replace(" ", "_"): identifier},
    )


__all__ = ["compare_and_set_heartbeat"]
