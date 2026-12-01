"""Value mapping and typed refusals for the H24 draft plan save.

The unit of work owns the transaction and the replay lookup. This module
preserves existing node ids, builds the next graph, and raises the canonical
validation and conflict errors.
"""

from __future__ import annotations

from dataclasses import replace
from typing import NoReturn

from application.use_cases.draft_graph_dto import DraftEdge, DraftNode
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.id_generator import IdGenerator
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import TopologyPhase


def build_node_ids(
    plan: PlanAggregate,
    drafts: tuple[DraftNode, ...],
) -> dict[str, str]:
    """Return stable ids for known keys and fresh ids for new keys."""
    existing = plan.nodes_by_key
    ids: dict[str, str] = {}
    for node in drafts:
        stored = existing.get(node.key)
        ids[node.key] = stored.node_id if stored is not None else IdGenerator.node_id()
    return ids


def build_nodes(
    plan: PlanAggregate,
    drafts: tuple[DraftNode, ...],
    ids: dict[str, str],
    stamp: int,
) -> tuple[PlanNode, ...]:
    """Merge submitted fields into stored rows while preserving recovery state."""
    existing = plan.nodes_by_key
    nodes: list[PlanNode] = []
    for draft in drafts:
        parent_id = None if draft.parent_key is None else ids[draft.parent_key]
        stored = existing.get(draft.key)
        if stored is None:
            nodes.append(
                PlanNode(
                    node_id=ids[draft.key],
                    plan_id=plan.plan_id,
                    node_key=draft.key,
                    level=draft.level,
                    paths=draft.paths,
                    artifact_paths=draft.artifact_paths,
                    parent_node_id=parent_id,
                    title=draft.title or draft.key,
                    description=draft.description or "",
                    invariants=draft.invariants,
                    gate_profile=draft.gate_profile,
                    created_at_epoch_ms=stamp,
                    updated_at_epoch_ms=stamp,
                )
            )
            continue
        nodes.append(
            replace(
                stored,
                level=draft.level,
                paths=draft.paths,
                artifact_paths=draft.artifact_paths or stored.artifact_paths,
                parent_node_id=parent_id,
                title=stored.title if draft.title is None else draft.title,
                description=stored.description if draft.description is None else draft.description,
                invariants=stored.invariants if draft.invariants is None else draft.invariants,
                gate_profile=(
                    stored.gate_profile if draft.gate_profile is None else draft.gate_profile
                ),
                updated_at_epoch_ms=stamp,
            )
        )
    return tuple(nodes)


def build_edges(
    drafts: tuple[DraftEdge, ...],
    ids: dict[str, str],
) -> tuple[PlanEdge, ...]:
    """Map normalized key edges to their committed node ids."""
    edges: list[PlanEdge] = []
    for draft in drafts:
        source = ids.get(draft.source_key)
        target = ids.get(draft.target_key)
        if source is None or target is None:
            missing_endpoint(draft.source_key, draft.target_key)
        edges.append(PlanEdge(src_node_id=source, dst_node_id=target, kind=draft.kind))
    edges.sort(key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    return tuple(edges)


def request_conflict(request_id: str) -> NoReturn:
    """Reject a request id that was already used with another payload."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"request '{request_id}' was already used with a different payload",
        hint="Reuse the original draft and expected revision for this request id",
        details={"check": "request_digest", "request_id": request_id},
    )


def plan_not_found(plan_id: str, project_id: str) -> NoReturn:
    """Reject a plan that is absent from this project."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"draft plan '{plan_id}' was not found in this project",
        details={"check": "plan_scope", "plan_id": plan_id, "project_id": project_id},
    )


def plan_not_draft(plan_id: str, phase: TopologyPhase) -> NoReturn:
    """Reject a graph save after the plan left the draft phase."""
    raise AconsoleError(
        code=ErrorCode.PLAN_FROZEN,
        category=ErrorCategory.DOMAIN,
        message=f"plan '{plan_id}' is no longer a draft",
        hint="Reload the plan before saving an editable draft graph",
        details={"check": "phase", "plan_id": plan_id, "phase": phase.value},
    )


def draft_revision_conflict(plan_id: str, expected: int, current: int) -> NoReturn:
    """Raise the canonical optimistic-lock conflict for one draft revision."""
    raise AconsoleError(
        code=ErrorCode.NODE_VERSION_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=f"Plan '{plan_id}' draft revision mismatch: expected {expected}, actual {current}",
        hint="Reload the draft revision and retry the save",
        details={
            "check": "draft_revision",
            "plan_id": plan_id,
            "expected_revision": expected,
            "current_revision": current,
        },
    )


def missing_endpoint(source_key: str, target_key: str) -> NoReturn:
    """Reject an edge that lost an endpoint during id mapping."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="edge references a node outside the submitted graph",
        details={"check": "edge_endpoint", "source": source_key, "target": target_key},
    )


__all__ = [
    "build_edges",
    "build_node_ids",
    "build_nodes",
    "draft_revision_conflict",
    "missing_endpoint",
    "plan_not_draft",
    "plan_not_found",
    "request_conflict",
]
