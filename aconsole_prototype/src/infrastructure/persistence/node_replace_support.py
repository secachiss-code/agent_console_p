"""Value construction and typed refusals for one H07 node replacement."""

from __future__ import annotations

from typing import NoReturn

from application.use_cases.draft_graph_dto import DraftNode
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus, TopologyPhase

_ELIGIBLE_STATUSES = (NodeStatus.BLOCKED, NodeStatus.FAILED, NodeStatus.PENDING)


def require_eligible(node: PlanNode) -> None:
    """Refuse a node that already reached a non-replaceable terminal state."""
    if node.status in _ELIGIBLE_STATUSES:
        return
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Cannot supersede node in status {node.status.value}",
        details={"check": "status", "node_id": node.node_id, "status": node.status.value},
    )


def require_fresh_key(
    plan: PlanAggregate,
    old: PlanNode,
    replacement: DraftNode,
) -> None:
    """Reject a logical key that would collide with the retained old row."""
    if replacement.key == old.node_key or replacement.key in plan.nodes_by_key:
        invalid(
            f"replacement key '{replacement.key}' already exists in plan '{plan.plan_id}'",
            check="node_key",
            node_key=replacement.key,
        )
    if replacement.parent_key is not None:
        if replacement.parent_key != replacement.key and (
            replacement.parent_key not in plan.nodes_by_key
        ):
            invalid(
                f"replacement parent '{replacement.parent_key}' is outside the plan",
                check="parent_key",
                parent_key=replacement.parent_key,
            )


def parent_id(
    plan: PlanAggregate,
    old: PlanNode,
    replacement: DraftNode,
    new_id: str,
) -> str | None:
    """Resolve the submitted parent or keep the retired node's hierarchy slot."""
    if replacement.parent_key is None:
        return old.parent_node_id
    if replacement.parent_key == replacement.key:
        return new_id
    parent = plan.nodes_by_key.get(replacement.parent_key)
    if parent is None:
        invalid(
            f"replacement parent '{replacement.parent_key}' is outside the plan",
            check="parent_key",
            parent_key=replacement.parent_key,
        )
    return parent.node_id


def replacement_node(
    plan: PlanAggregate,
    old: PlanNode,
    replacement: DraftNode,
    new_id: str,
    parent_node_id: str | None,
    stamp: int,
) -> PlanNode:
    """Build a clean pending node while preserving the scheduling policy."""
    return PlanNode(
        node_id=new_id,
        plan_id=plan.plan_id,
        node_key=replacement.key,
        level=replacement.level,
        paths=replacement.paths,
        artifact_paths=replacement.artifact_paths,
        status=NodeStatus.PENDING,
        review_required=old.review_required,
        max_attempts=old.max_attempts,
        attempts_used=0,
        priority=old.priority,
        parent_node_id=parent_node_id,
        title=replacement.title or replacement.key,
        description=replacement.description or "",
        invariants=replacement.invariants,
        gate_profile=replacement.gate_profile,
        created_at_epoch_ms=stamp,
        updated_at_epoch_ms=stamp,
    )


def rewired_edges(
    edges: tuple[PlanEdge, ...],
    old_id: str,
    new_id: str,
) -> tuple[PlanEdge, ...]:
    """Move every incident edge to the replacement and drop duplicate pairs."""
    remap = {old_id: new_id}
    seen: set[tuple[str, str]] = set()
    rewired: list[PlanEdge] = []
    for edge in edges:
        source = remap.get(edge.src_node_id, edge.src_node_id)
        target = remap.get(edge.dst_node_id, edge.dst_node_id)
        pair = (source, target)
        if pair in seen:
            continue
        seen.add(pair)
        rewired.append(PlanEdge(source, target, edge.kind))
    rewired.sort(key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    return tuple(rewired)


def revoke_lease(node: PlanNode, stamp: int) -> None:
    """Advance the fence and clear every column of the retired lease."""
    node.fence += 1
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0
    node.updated_at_epoch_ms = stamp


def role_forbidden() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.ROLE_FORBIDDEN,
        category=ErrorCategory.SECURITY,
        message="Only HUMAN operator can replace a plan node",
        details={"check": "actor"},
    )


def phase_refusal(plan_id: str, phase: TopologyPhase) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.PLAN_FROZEN,
        category=ErrorCategory.DOMAIN,
        message=f"plan '{plan_id}' is not frozen",
        hint="Replace a node only after the plan topology was frozen",
        details={"check": "phase", "plan_id": plan_id, "phase": phase.value},
    )


def invalid(message: str, **details: object) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "invalid",
    "parent_id",
    "phase_refusal",
    "replacement_node",
    "require_eligible",
    "require_fresh_key",
    "revoke_lease",
    "rewired_edges",
    "role_forbidden",
]
