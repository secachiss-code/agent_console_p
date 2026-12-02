"""One compare-and-set claim inside the caller's writer transaction.

The plan is reloaded after the writer opened ``BEGIN IMMEDIATE``, so the
readiness, path-scope, version, and live-lease checks all observe the exact row
that the claim will replace. The claimed node then advances its fence and
attempt counter through :meth:`PlanNode.claim`, stores the owner, boot id,
expiry, and the next row version, and is written by the same callback. A stale
version or a candidate that stopped being ready changes no row.
"""

from __future__ import annotations

import sqlite3
import time

from application.use_cases.claim_node import LeaseReceipt
from application.use_cases.list_ready_nodes import (
    Scope,
    live_scopes,
    readiness_issue,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.node_sql import (
    SELECT_NODE_PLAN_SCOPE,
    UPDATE_NODE_CLAIM_IF_VERSION,
)
from infrastructure.persistence.node_version_ops import current_state, node_version_conflict
from infrastructure.persistence.plan_queries import one
from infrastructure.persistence.plan_repository import load_plan
from infrastructure.persistence.plan_validation import now_ms

_LEASE_TTL_SECONDS = 900.0
_ACTIVE_NODE_STATUSES: tuple[NodeStatus, ...] = (
    NodeStatus.IN_PROGRESS,
    NodeStatus.VERIFYING,
)


def compare_and_set_claim(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    expected_version: int,
    lease_id: str,
    tab_id: str,
    boot_id: str | None = None,
) -> LeaseReceipt:
    """Recheck one candidate and persist its claim, or raise a typed refusal."""
    safe_node_id = _required_text(node_id, "node_id")
    safe_expected = _required_version(expected_version, "expected_version")
    safe_lease_id = _required_text(lease_id, "lease_id")
    safe_tab_id = _required_text(tab_id, "tab_id")
    plan_id = _plan_id_for_node(connection, project_id, safe_node_id)
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        raise _plan_not_found(plan_id)
    node = plan.by_id(safe_node_id)
    if node is None:
        raise _node_not_found(safe_node_id)
    now = time.time()
    if _is_same_claim(node, safe_lease_id, safe_tab_id, now):
        return _receipt(plan, node)
    if node.version != safe_expected:
        node_version_conflict(
            node.node_id,
            safe_expected,
            node.version,
            expected_fence=None,
            current_fence=node.fence,
        )
    _expire_or_reject_lease(node, now)
    _ensure_ready(plan, node, safe_tab_id, now)

    stamp = now_ms()
    old_fence = node.fence
    _ = node.claim(safe_tab_id, safe_lease_id, ttl_seconds=_LEASE_TTL_SECONDS)
    node.lease_boot_id = boot_id
    _persist_claim(
        connection,
        node,
        safe_expected,
        old_fence,
        stamp,
    )
    node.version = safe_expected + 1
    node.updated_at_epoch_ms = stamp
    return _receipt(plan, node)


def _persist_claim(
    connection: sqlite3.Connection,
    node: PlanNode,
    expected_version: int,
    expected_fence: int,
    stamp: int,
) -> None:
    """Move the stored row with version and previous-fence predicates."""
    cursor = connection.execute(
        UPDATE_NODE_CLAIM_IF_VERSION,
        (
            node.status.value,
            stamp,
            node.attempts_used,
            node.fence,
            node.lease_id,
            node.lease_tab_id,
            node.lease_boot_id,
            int(round(node.lease_expires_at * 1000.0)),
            node.node_id,
            node.plan_id,
            expected_version,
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
    node_version_conflict(
        node.node_id,
        expected_version,
        None if current is None else current[0],
        expected_fence=expected_fence,
        current_fence=None if current is None else current[1],
    )


def _is_same_claim(
    node: PlanNode,
    lease_id: str,
    tab_id: str,
    now: float,
) -> bool:
    """Return the committed claim for an identical retry without advancing it."""
    return (
        node.status in _ACTIVE_NODE_STATUSES
        and node.lease_id == lease_id
        and node.lease_tab_id == tab_id
        and node.lease_expires_at > now
    )


def _expire_or_reject_lease(
    node: PlanNode,
    now: float,
) -> None:
    """Clear an expired lease or refuse while another live lease is held."""
    if node.lease_id is None:
        return
    if node.status not in _ACTIVE_NODE_STATUSES:
        _clear_lease(node)
        return
    if node.lease_expires_at <= now:
        node.status = NodeStatus.PENDING
        _clear_lease(node)
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Node '{node.node_key}' already has a live lease",
        hint="Wait for the active lease to expire or finish before claiming",
        details={
            "check": "lease",
            "node_id": node.node_id,
            "node_key": node.node_key,
            "lease_id": node.lease_id,
            "lease_tab_id": node.lease_tab_id,
        },
    )


def _clear_lease(node: PlanNode) -> None:
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0


def _ensure_ready(
    plan: PlanAggregate,
    node: PlanNode,
    tab_id: str,
    now: float,
) -> None:
    """Recheck the H02 projection and the path-scope exclusion in the writer."""
    scopes = live_scopes(
        plan,
        exclude_tab_id=tab_id,
        exclude_node_id=node.node_id,
        now=now,
    )
    issue = readiness_issue(plan, node, scopes, now=now)
    if issue is None:
        return
    if issue.check == "attempts":
        raise AconsoleError(
            code=ErrorCode.ATTEMPTS_EXHAUSTED,
            category=ErrorCategory.DOMAIN,
            message=issue.message,
            hint="Operator must resolve via acceptCommit or replaceNode",
            details={"check": "attempts", "node_id": node.node_id},
        )
    if issue.check == "paths_overlap":
        raise _scope_overlap(node, issue.conflicting_scope)
    raise _not_ready(
        node,
        issue.check,
        issue.message,
        **_readiness_details(plan, node, issue.unfinished_predecessors),
    )


def _scope_overlap(node: PlanNode, conflict: Scope | None) -> AconsoleError:
    conflicting_node_key = None if conflict is None else conflict.node_key
    conflicting_node_id = None if conflict is None else conflict.node_id
    label = conflicting_node_key or conflicting_node_id or "scope"
    return AconsoleError(
        code=ErrorCode.SCOPE_VIOLATION,
        category=ErrorCategory.DOMAIN,
        message=f"Node '{node.node_key}' paths overlap active node '{label}'",
        hint="Choose another ready node or wait for the active scope to finish",
        details={
            "check": "paths_overlap",
            "node_id": node.node_id,
            "node_key": node.node_key,
            "conflicting_node_id": conflicting_node_id,
            "conflicting_node_key": conflicting_node_key,
        },
    )


def _readiness_details(
    plan: PlanAggregate,
    node: PlanNode,
    unfinished: tuple[str, ...],
) -> dict[str, object]:
    details: dict[str, object] = {}
    if unfinished:
        details["unfinished_predecessors"] = unfinished
    if node.status is not NodeStatus.PENDING:
        details["status"] = node.status.value
    details["phase"] = plan.topology.phase.value
    return details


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
        raise _node_not_found(node_id)
    return _required_text(row[0], "plan_id")


def _plan_not_found(plan_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"plan '{plan_id}' was not found in this project",
        details={"check": "plan_scope", "plan_id": plan_id},
    )


def _node_not_found(node_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"plan node '{node_id}' was not found in this project",
        details={"check": "node_scope", "node_id": node_id},
    )


def _not_ready(
    node: PlanNode,
    check: str,
    message: str,
    **details: object,
) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=message,
        details={
            "check": check,
            "node_id": node.node_id,
            "node_key": node.node_key,
            **details,
        },
    )


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"{field} must be a non-empty string",
            details={"check": field},
        )
    return value


def _required_version(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"{field} must be a non-negative integer",
            details={"check": field},
        )
    return value


__all__ = ["compare_and_set_claim"]
