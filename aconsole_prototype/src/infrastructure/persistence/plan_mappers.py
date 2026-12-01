"""Validate plan graph rows and map them to the D18 aggregate."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import TopologyPhase
from infrastructure.persistence import plan_validation as _pv
from infrastructure.persistence.plan_sql import EDGE_COLUMNS, NODE_COLUMNS, TOPOLOGY_COLUMNS

_EDGE_KINDS = ("blocks", "informs")


@dataclass(frozen=True, slots=True)
class _TopologyFields:
    plan_id: str
    project_id: str
    title: str
    phase: TopologyPhase
    baseline_nodes: int
    gross_added: int
    growth_limit_ratio: float
    contract_sha256: str | None
    gates_sha256: str | None
    frozen_at_epoch_ms: int | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int
    draft_revision: int


def assemble_plan(
    topology_row: tuple[object, ...],
    node_rows: Sequence[tuple[object, ...]],
    edge_rows: Sequence[tuple[object, ...]],
) -> PlanAggregate:
    """Build a deterministic aggregate and validate every stored reference."""
    fields = row_to_topology(topology_row)
    nodes = [row_to_node(row) for row in node_rows]
    nodes.sort(key=lambda node: node.node_id)
    by_id: dict[str, PlanNode] = {}
    by_key: dict[str, PlanNode] = {}
    for node in nodes:
        if node.plan_id != fields.plan_id:
            raise _pv.integrity("plan_id", "belongs to another plan")
        if node.node_id in by_id:
            raise _pv.integrity("node_id", f"is duplicated ({node.node_id})")
        if node.node_key in by_key:
            raise _pv.integrity("node_key", f"is duplicated ({node.node_key})")
        by_id[node.node_id] = node
        by_key[node.node_key] = node
    for node in nodes:
        parent = node.parent_node_id
        if parent is None:
            continue
        if parent == node.node_id or parent not in by_id:
            raise _pv.integrity("parent_node_id", f"points outside plan ({parent})")

    edges = [row_to_edge(row) for row in edge_rows]
    edges.sort(key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    seen: set[tuple[str, str]] = set()
    for edge in edges:
        if edge.src_node_id not in by_id or edge.dst_node_id not in by_id:
            raise _pv.integrity("endpoint", "points outside plan")
        key = (edge.src_node_id, edge.dst_node_id)
        if key in seen:
            raise _pv.integrity("endpoint", "duplicates another edge")
        seen.add(key)

    topology = PlanTopology(
        plan_id=fields.plan_id,
        title=fields.title,
        phase=fields.phase,
        baseline_nodes=fields.baseline_nodes,
        gross_added=fields.gross_added,
        growth_limit_ratio=fields.growth_limit_ratio,
        contract_sha256=fields.contract_sha256,
        gates_sha256=fields.gates_sha256,
        draft_revision=fields.draft_revision,
    )
    return PlanAggregate(
        topology=topology,
        nodes=tuple(nodes),
        edges=tuple(edges),
        project_id=fields.project_id,
        frozen_at_epoch_ms=fields.frozen_at_epoch_ms,
        created_at_epoch_ms=fields.created_at_epoch_ms,
        updated_at_epoch_ms=fields.updated_at_epoch_ms,
    )


def row_to_topology(row: tuple[object, ...]) -> _TopologyFields:
    _pv.shape(row, TOPOLOGY_COLUMNS, "plan_topologies")
    return _TopologyFields(
        plan_id=_pv.required_text(row[0], "plan_id"),
        project_id=_pv.required_text(row[1], "project_id"),
        title=_pv.required_text(row[2], "title"),
        phase=_pv.phase(row[3]),
        baseline_nodes=_pv.integer(row[4], "baseline_nodes"),
        gross_added=_pv.integer(row[5], "gross_added"),
        growth_limit_ratio=_pv.number(row[6], "growth_limit_ratio"),
        contract_sha256=_pv.optional_text(row[7], "contract_sha256"),
        gates_sha256=_pv.optional_text(row[8], "gates_sha256"),
        frozen_at_epoch_ms=_pv.optional_integer(row[9], "frozen_at_epoch_ms"),
        created_at_epoch_ms=_pv.integer(row[10], "created_at_epoch_ms"),
        updated_at_epoch_ms=_pv.integer(row[11], "updated_at_epoch_ms"),
        draft_revision=_pv.integer(row[12], "draft_revision"),
    )


def row_to_node(row: tuple[object, ...]) -> PlanNode:
    _pv.shape(row, NODE_COLUMNS, "plan_nodes")
    return PlanNode(
        node_id=_pv.required_text(row[0], "node_id"),
        plan_id=_pv.required_text(row[1], "plan_id"),
        node_key=_pv.required_text(row[3], "node_key"),
        level=_pv.level(row[4]),
        paths=_pv.text_tuple(row[7], "paths_json"),
        artifact_paths=_pv.text_tuple(row[8], "artifact_paths_json"),
        status=_pv.status(row[11]),
        review_required=_pv.flag(row[12], "review_required"),
        max_attempts=_pv.integer(row[13], "max_attempts"),
        attempts_used=_pv.integer(row[14], "attempts_used"),
        priority=_pv.number(row[15], "priority"),
        lease_id=_pv.optional_text(row[16], "lease_id"),
        fence=_pv.integer(row[17], "fence"),
        lease_tab_id=_pv.optional_text(row[18], "lease_tab_id"),
        lease_expires_at=_pv.integer(row[19], "lease_expires_at_epoch_ms") / 1000.0,
        accepted_commit_oid=_pv.optional_text(row[20], "accepted_commit_oid"),
        accepted_report_ref=_pv.optional_text(row[21], "accepted_report_ref"),
        superseded_by_node_id=_pv.optional_text(row[22], "superseded_by_node_id"),
        model_override=_pv.optional_text(row[23], "model_override"),
        parent_node_id=_pv.optional_text(row[2], "parent_node_id"),
        title=_pv.required_text(row[5], "title"),
        description=_pv.required_text(row[6], "description"),
        invariants=_pv.optional_text(row[9], "invariants"),
        gate_profile=_pv.gate_profile(row[10]),
        created_at_epoch_ms=_pv.integer(row[24], "created_at_epoch_ms"),
        updated_at_epoch_ms=_pv.integer(row[25], "updated_at_epoch_ms"),
        version=_pv.integer(row[26], "version"),
        lease_boot_id=_pv.optional_text(row[27], "lease_boot_id"),
    )


def row_to_edge(row: tuple[object, ...]) -> PlanEdge:
    _pv.shape(row, EDGE_COLUMNS, "plan_edges")
    kind = _pv.required_text(row[2], "kind")
    if kind not in _EDGE_KINDS:
        raise _pv.integrity("kind", f"has unknown value {kind!r}")
    return PlanEdge(
        src_node_id=_pv.required_text(row[0], "src_node_id"),
        dst_node_id=_pv.required_text(row[1], "dst_node_id"),
        kind=kind,
    )


__all__ = [
    "assemble_plan",
    "row_to_edge",
    "row_to_node",
    "row_to_topology",
]
