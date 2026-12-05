"""Commit one H15 plan completion inside the caller's writer transaction.

The plan graph is reloaded after the writer opened ``BEGIN IMMEDIATE``. Only a
frozen plan at the expected draft revision may complete, every required L1 node
must already be in a legal terminal status, and no node may still hold a live
lease. The domain transition then moves the topology to ``COMPLETED`` and the
durable audit row is inserted in the same callback. A repeated request reads
that audit and returns the first terminal phase without another write.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus, TopologyPhase
from infrastructure.persistence.plan_complete_audit import (
    decode_phase,
    encode_outcome,
    request_digest,
    scope_key,
)
from infrastructure.persistence.plan_repository import load_plan
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_writer import save_topology
from infrastructure.persistence.replay_store import insert_replay, load_replay

_OPERATION = "plan.complete"
_REQUEST_ID = "complete"

_SATISFIED_STATUSES: tuple[NodeStatus, ...] = (
    NodeStatus.DONE,
    NodeStatus.ACCEPTED,
    NodeStatus.CANCELLED,
    NodeStatus.SUPERSEDED,
)


def complete_plan(
    connection: sqlite3.Connection,
    project_id: str,
    plan_id: str,
    expected_revision: int,
) -> TopologyPhase:
    """Complete one plan after rechecking every required obligation."""
    scope = scope_key(project_id, plan_id)
    record = load_replay(connection, _OPERATION, scope, _REQUEST_ID)
    if record is not None:
        return decode_phase(record)

    plan = load_plan(connection, project_id, plan_id)
    if plan is None:
        raise _plan_not_found(plan_id, project_id)
    if plan.topology.phase is TopologyPhase.COMPLETED:
        return TopologyPhase.COMPLETED
    if plan.topology.phase is not TopologyPhase.FROZEN:
        raise _phase_refusal(plan_id, plan.topology.phase)
    current = plan.topology.draft_revision
    if current != expected_revision:
        raise _revision_conflict(plan_id, expected_revision, current)

    stamp = now_ms()
    _require_no_live_leases(plan, stamp)
    _require_satisfied_obligations(plan)

    plan.topology.complete()
    updated = replace(plan, updated_at_epoch_ms=stamp)
    save_topology(connection, updated, project_id)
    insert_replay(
        connection,
        _OPERATION,
        scope,
        _REQUEST_ID,
        request_digest(project_id, plan_id, expected_revision),
        encode_outcome(plan_id, updated.topology.phase, current, stamp),
        stamp,
    )
    return updated.topology.phase


def _require_no_live_leases(plan: PlanAggregate, stamp: int) -> None:
    """Refuse completion while any node still owns an unexpired lease."""
    live = tuple(
        sorted(
            (
                node
                for node in plan.nodes
                if node.lease_id is not None and node.lease_expires_at * 1000.0 > stamp
            ),
            key=lambda node: (node.node_key, node.node_id),
        )
    )
    if not live:
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=(
            f"Plan '{plan.plan_id}' still has live leases on nodes "
            f"{', '.join(node.node_key for node in live)}"
        ),
        hint="Wait for the active lease to expire or finish before completing",
        details={
            "check": "lease",
            "plan_id": plan.plan_id,
            "node_ids": tuple(node.node_id for node in live),
            "node_keys": tuple(node.node_key for node in live),
        },
    )


def _require_satisfied_obligations(plan: PlanAggregate) -> None:
    """Refuse completion while a required L1 node is not legally terminal."""
    unfinished = tuple(
        node for node in plan.nodes if node.level == 1 and node.status not in _SATISFIED_STATUSES
    )
    if not unfinished:
        return
    unfinished = _ordered(unfinished)
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=(
            f"Plan '{plan.plan_id}' has unfinished required nodes: "
            f"{', '.join(node.node_key for node in unfinished)}"
        ),
        hint="Finish, accept, cancel, or replace every required L1 node first",
        details={
            "check": "status",
            "plan_id": plan.plan_id,
            "unfinished_node_ids": tuple(node.node_id for node in unfinished),
            "unfinished_node_keys": tuple(node.node_key for node in unfinished),
            "unfinished_nodes": tuple(node.node_id for node in unfinished),
            "statuses": {node.node_key: node.status.value for node in unfinished},
        },
    )


def _ordered(nodes: tuple[PlanNode, ...]) -> tuple[PlanNode, ...]:
    return tuple(sorted(nodes, key=lambda node: (node.node_key, node.node_id)))


def _plan_not_found(plan_id: str, project_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"draft plan '{plan_id}' was not found in this project",
        details={
            "check": "plan_scope",
            "plan_id": plan_id,
            "project_id": project_id,
        },
    )


def _phase_refusal(plan_id: str, phase: TopologyPhase) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.PLAN_FROZEN,
        category=ErrorCategory.DOMAIN,
        message=f"Only a FROZEN plan can transition to COMPLETED, got '{phase.value}'",
        hint="Freeze the plan before completing it",
        details={"check": "phase", "plan_id": plan_id, "phase": phase.value},
    )


def _revision_conflict(plan_id: str, expected: int, current: int) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.NODE_VERSION_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=f"Plan '{plan_id}' draft revision mismatch: expected {expected}, actual {current}",
        hint="Reload the plan revision and retry the completion",
        details={
            "check": "draft_revision",
            "plan_id": plan_id,
            "expected_revision": expected,
            "current_revision": current,
        },
    )


__all__ = ["complete_plan"]
