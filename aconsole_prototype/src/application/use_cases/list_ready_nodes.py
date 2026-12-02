"""Project the ready L1 nodes of one frozen plan.

H02 is the pure read-side projection used by ``node_claim`` and the scheduler.
It keeps a node only when the plan is frozen, the contract is present, the node
is a pending L1 node with attempt budget left, every incoming ``blocks`` edge
comes from a DONE or ACCEPTED node, no live lease is held, the L0 parent still
has a complete gate profile, and the node paths do not overlap a live scope.
The result is ordered by the stable node key, so callers receive a
deterministic queue independent of database row order.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus, TopologyPhase
from domain.policies.gate_profile_validator import GateProfileValidator
from domain.policies.scope_policy import ScopePolicy

_ACTIVE_NODE_STATUSES: tuple[NodeStatus, ...] = (
    NodeStatus.IN_PROGRESS,
    NodeStatus.VERIFYING,
)
_SATISFIED_PREDECESSOR_STATUSES: tuple[NodeStatus, ...] = (
    NodeStatus.DONE,
    NodeStatus.ACCEPTED,
)


@dataclass(frozen=True, slots=True)
class Scope:
    """One live path perimeter that a pending node must not overlap."""

    paths: tuple[str, ...]
    tab_id: str | None = None
    node_id: str | None = None
    node_key: str | None = None


@dataclass(frozen=True, slots=True)
class ReadinessIssue:
    """Why one node is absent from the ready projection."""

    check: str
    message: str
    unfinished_predecessors: tuple[str, ...] = ()
    conflicting_scope: Scope | None = None


# H02 speaks about ready nodes; the domain node already carries every field that
# the scheduler and claim call need. Keeping the alias avoids a lossy copy.
ReadyNode = PlanNode


def list_ready(
    plan: PlanAggregate,
    live_scopes: tuple[Scope, ...] = (),
    *,
    now: float | None = None,
) -> tuple[ReadyNode, ...]:
    """Return the ready L1 nodes ordered by stable node key."""
    clock = time.time() if now is None else now
    ready = [
        node for node in plan.nodes if readiness_issue(plan, node, live_scopes, now=clock) is None
    ]
    ready.sort(key=lambda node: (node.node_key, node.node_id))
    return tuple(ready)


def readiness_issue(
    plan: PlanAggregate,
    node: PlanNode,
    live_scopes: tuple[Scope, ...] = (),
    *,
    now: float | None = None,
) -> ReadinessIssue | None:
    """Return the first reason ``node`` is not ready, or ``None`` when ready."""
    clock = time.time() if now is None else now
    if plan.topology.phase is not TopologyPhase.FROZEN:
        return ReadinessIssue(
            "plan_phase",
            f"Plan '{plan.plan_id}' is not frozen",
        )
    if plan.topology.contract_sha256 is None:
        return ReadinessIssue(
            "contract",
            f"Plan '{plan.plan_id}' has no frozen contract",
        )
    if node.level != 1:
        return ReadinessIssue(
            "level",
            f"Only L1 nodes can be ready, got level {node.level}",
        )
    if node.status is not NodeStatus.PENDING:
        return ReadinessIssue(
            "status",
            f"Node '{node.node_key}' is not pending",
        )
    if node.attempts_used >= node.max_attempts:
        return ReadinessIssue(
            "attempts",
            f"Node '{node.node_key}' exhausted {node.max_attempts} attempts",
        )
    if _has_live_lease(node, clock):
        return ReadinessIssue(
            "lease",
            f"Node '{node.node_key}' already has a live lease",
        )
    unfinished = unfinished_predecessors(plan, node)
    if unfinished:
        return ReadinessIssue(
            "predecessors",
            f"Node '{node.node_key}' has unfinished blocking predecessors",
            unfinished_predecessors=unfinished,
        )
    if not _parent_profile_complete(plan, node):
        return ReadinessIssue(
            "contract",
            f"Node '{node.node_key}' parent has an incomplete gate profile",
        )
    conflict = overlapping_scope(node, live_scopes)
    if conflict is not None:
        return ReadinessIssue(
            "paths_overlap",
            f"Node '{node.node_key}' paths overlap an active scope",
            conflicting_scope=conflict,
        )
    return None


def unfinished_predecessors(plan: PlanAggregate, node: PlanNode) -> tuple[str, ...]:
    """Return the keys of blocking predecessors not yet done or accepted."""
    by_id = plan.nodes_by_id
    unfinished: list[str] = []
    for edge in plan.edges:
        if edge.kind != "blocks" or edge.dst_node_id != node.node_id:
            continue
        source = by_id.get(edge.src_node_id)
        if source is None:
            unfinished.append(edge.src_node_id)
        elif source.status not in _SATISFIED_PREDECESSOR_STATUSES:
            unfinished.append(source.node_key)
    return tuple(sorted(set(unfinished)))


def overlapping_scope(
    node: PlanNode,
    live_scopes: tuple[Scope, ...],
) -> Scope | None:
    """Return the first live scope whose paths overlap the node, if any."""
    for scope in live_scopes:
        if ScopePolicy.paths_overlap(node.paths, scope.paths):
            return scope
    return None


def live_scopes(
    plan: PlanAggregate,
    *,
    exclude_tab_id: str | None = None,
    exclude_node_id: str | None = None,
    now: float | None = None,
) -> tuple[Scope, ...]:
    """Project active, unexpired leases into the path scopes of a plan."""
    clock = time.time() if now is None else now
    scopes: list[Scope] = []
    for node in plan.nodes:
        if node.node_id == exclude_node_id:
            continue
        if node.status not in _ACTIVE_NODE_STATUSES:
            continue
        if node.lease_tab_id is not None and node.lease_tab_id == exclude_tab_id:
            continue
        if 0.0 < node.lease_expires_at <= clock:
            continue
        scopes.append(
            Scope(
                paths=node.paths,
                tab_id=node.lease_tab_id,
                node_id=node.node_id,
                node_key=node.node_key,
            )
        )
    scopes.sort(key=lambda scope: (scope.node_id or "", scope.tab_id or ""))
    return tuple(scopes)


def _has_live_lease(node: PlanNode, now: float) -> bool:
    return node.lease_id is not None and node.lease_expires_at > now


def _parent_profile_complete(plan: PlanAggregate, node: PlanNode) -> bool:
    if node.parent_node_id is None:
        return True
    parent = plan.by_id(node.parent_node_id)
    if parent is None or parent.level != 0:
        return True
    profile = parent.gate_profile
    if not profile:
        return False
    return all(profile.get(key) for key in GateProfileValidator.REQUIRED_KEYS)


__all__ = [
    "ReadinessIssue",
    "ReadyNode",
    "Scope",
    "list_ready",
    "live_scopes",
    "overlapping_scope",
    "readiness_issue",
    "unfinished_predecessors",
]
