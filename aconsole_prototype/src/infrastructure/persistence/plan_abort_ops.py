"""Abort one plan and revoke its live execution rights in one writer commit.

The topology phase, every active node lease, and every running L2 attempt move
together. The caller's transaction is reused, so a failure while abandoning an
attempt rolls the phase, node fences, and lease columns back as well.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

from application.use_cases.abort_plan_dto import AbortedPlan
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import ActorRole, AttemptStatus, NodeStatus, TopologyPhase
from infrastructure.persistence.plan_repository import load_plan
from infrastructure.persistence.plan_sql import ABANDON_RUNNING_ATTEMPTS
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_writer import save_plan

_ACTIVE_NODE_STATUSES = (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING)
_TERMINAL_NODE_STATUSES = (
    NodeStatus.DONE,
    NodeStatus.ACCEPTED,
    NodeStatus.SUPERSEDED,
)


def abort_plan(
    connection: sqlite3.Connection,
    project_id: str,
    plan_id: str,
    actor: ActorRole,
) -> AbortedPlan:
    """Move the plan to ABORTED and revoke every live claim in one commit."""
    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        raise _plan_not_found(plan_id)
    if plan.topology.phase == TopologyPhase.ABORTED:
        return _snapshot(plan, (), 0, changed=False)
    stamp = now_ms()
    plan.topology.abort(actor)
    cancelled = _cancel_active_nodes(plan.nodes, actor, stamp)
    updated = replace(plan, updated_at_epoch_ms=stamp)
    save_plan(connection, updated, project_id)
    abandoned = _abandon_running_attempts(connection, plan_id, stamp)
    return _snapshot(updated, cancelled, abandoned, changed=True)


def _cancel_active_nodes(
    nodes: tuple[PlanNode, ...],
    actor: ActorRole,
    stamp: int,
) -> tuple[str, ...]:
    """Cancel every active claim, clear its lease, and advance its fence."""
    cancelled: list[str] = []
    for node in nodes:
        if node.status not in _ACTIVE_NODE_STATUSES and node.lease_id is None:
            continue
        if node.status not in _TERMINAL_NODE_STATUSES:
            node.cancel(actor)
        node.fence += 1
        node.lease_id = None
        node.lease_tab_id = None
        node.lease_boot_id = None
        node.lease_expires_at = 0.0
        node.updated_at_epoch_ms = stamp
        cancelled.append(node.node_id)
    return tuple(cancelled)


def _abandon_running_attempts(
    connection: sqlite3.Connection,
    plan_id: str,
    stamp: int,
) -> int:
    """End every running L2 attempt of the plan as abandoned."""
    cursor = connection.execute(
        ABANDON_RUNNING_ATTEMPTS,
        (
            AttemptStatus.ABANDONED.value,
            stamp,
            "plan_aborted",
            AttemptStatus.RUNNING.value,
            plan_id,
        ),
    )
    try:
        affected = cursor.rowcount
    finally:
        cursor.close()
    return affected if affected > 0 else 0


def _snapshot(
    plan: PlanAggregate,
    cancelled_node_ids: tuple[str, ...],
    abandoned_attempts: int,
    *,
    changed: bool,
) -> AbortedPlan:
    return AbortedPlan(
        plan_id=plan.topology.plan_id,
        project_id=plan.project_id,
        phase=plan.topology.phase,
        cancelled_node_ids=cancelled_node_ids,
        abandoned_attempts=abandoned_attempts,
        aborted_at_epoch_ms=plan.updated_at_epoch_ms,
        changed=changed,
    )


def _plan_not_found(plan_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"draft plan '{plan_id}' was not found in this project",
        details={"check": "plan_scope", "plan_id": plan_id},
    )


__all__ = ["abort_plan"]
