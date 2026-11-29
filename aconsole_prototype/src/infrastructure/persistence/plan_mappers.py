"""Validate plan graph rows and map them to the D18 aggregate."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import TopologyPhase
from infrastructure.persistence.plan_sql import EDGE_COLUMNS, NODE_COLUMNS, TOPOLOGY_COLUMNS
from infrastructure.persistence.plan_validation import (
    flag as _flag,
)
from infrastructure.persistence.plan_validation import (
    gate_profile as _gate_profile,
)
from infrastructure.persistence.plan_validation import (
    integer as _integer,
)
from infrastructure.persistence.plan_validation import (
    integrity as _integrity,
)
from infrastructure.persistence.plan_validation import (
    level as _level,
)
from infrastructure.persistence.plan_validation import (
    number as _number,
)
from infrastructure.persistence.plan_validation import (
    optional_integer as _optional_integer,
)
from infrastructure.persistence.plan_validation import optional_text as _optional_text
from infrastructure.persistence.plan_validation import (
    phase as _phase,
)
from infrastructure.persistence.plan_validation import (
    required_text as _text,
)
from infrastructure.persistence.plan_validation import (
    shape as _shape,
)
from infrastructure.persistence.plan_validation import (
    status as _status,
)
from infrastructure.persistence.plan_validation import (
    text_tuple as _text_tuple,
)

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
            raise _integrity("plan_id", "belongs to another plan")
        if node.node_id in by_id:
            raise _integrity("node_id", f"is duplicated ({node.node_id})")
        if node.node_key in by_key:
            raise _integrity("node_key", f"is duplicated ({node.node_key})")
        by_id[node.node_id] = node
        by_key[node.node_key] = node
    for node in nodes:
        parent = node.parent_node_id
        if parent is None:
            continue
        if parent == node.node_id or parent not in by_id:
            raise _integrity("parent_node_id", f"points outside plan ({parent})")

    edges = [row_to_edge(row) for row in edge_rows]
    edges.sort(key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    seen: set[tuple[str, str]] = set()
    for edge in edges:
        if edge.src_node_id not in by_id or edge.dst_node_id not in by_id:
            raise _integrity("endpoint", "points outside plan")
        key = (edge.src_node_id, edge.dst_node_id)
        if key in seen:
            raise _integrity("endpoint", "duplicates another edge")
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
    _shape(row, TOPOLOGY_COLUMNS, "plan_topologies")
    return _TopologyFields(
        plan_id=_text(row[0], "plan_id"),
        project_id=_text(row[1], "project_id"),
        title=_text(row[2], "title"),
        phase=_phase(row[3]),
        baseline_nodes=_integer(row[4], "baseline_nodes"),
        gross_added=_integer(row[5], "gross_added"),
        growth_limit_ratio=_number(row[6], "growth_limit_ratio"),
        contract_sha256=_optional_text(row[7], "contract_sha256"),
        gates_sha256=_optional_text(row[8], "gates_sha256"),
        frozen_at_epoch_ms=_optional_integer(row[9], "frozen_at_epoch_ms"),
        created_at_epoch_ms=_integer(row[10], "created_at_epoch_ms"),
        updated_at_epoch_ms=_integer(row[11], "updated_at_epoch_ms"),
    )


def row_to_node(row: tuple[object, ...]) -> PlanNode:
    _shape(row, NODE_COLUMNS, "plan_nodes")
    return PlanNode(
        node_id=_text(row[0], "node_id"),
        plan_id=_text(row[1], "plan_id"),
        node_key=_text(row[3], "node_key"),
        level=_level(row[4]),
        paths=_text_tuple(row[7], "paths_json"),
        artifact_paths=_text_tuple(row[8], "artifact_paths_json"),
        status=_status(row[11]),
        review_required=_flag(row[12], "review_required"),
        max_attempts=_integer(row[13], "max_attempts"),
        attempts_used=_integer(row[14], "attempts_used"),
        priority=_number(row[15], "priority"),
        lease_id=_optional_text(row[16], "lease_id"),
        fence=_integer(row[17], "fence"),
        lease_tab_id=_optional_text(row[18], "lease_tab_id"),
        lease_expires_at=_integer(row[19], "lease_expires_at_epoch_ms") / 1000.0,
        accepted_commit_oid=_optional_text(row[20], "accepted_commit_oid"),
        accepted_report_ref=_optional_text(row[21], "accepted_report_ref"),
        superseded_by_node_id=_optional_text(row[22], "superseded_by_node_id"),
        model_override=_optional_text(row[23], "model_override"),
        parent_node_id=_optional_text(row[2], "parent_node_id"),
        title=_text(row[5], "title"),
        description=_text(row[6], "description"),
        invariants=_optional_text(row[9], "invariants"),
        gate_profile=_gate_profile(row[10]),
        created_at_epoch_ms=_integer(row[24], "created_at_epoch_ms"),
        updated_at_epoch_ms=_integer(row[25], "updated_at_epoch_ms"),
        version=_integer(row[26], "version"),
        lease_boot_id=_optional_text(row[27], "lease_boot_id"),
    )


def row_to_edge(row: tuple[object, ...]) -> PlanEdge:
    _shape(row, EDGE_COLUMNS, "plan_edges")
    kind = _text(row[2], "kind")
    if kind not in _EDGE_KINDS:
        raise _integrity("kind", f"has unknown value {kind!r}")
    return PlanEdge(
        src_node_id=_text(row[0], "src_node_id"),
        dst_node_id=_text(row[1], "dst_node_id"),
        kind=kind,
    )


__all__ = [
    "assemble_plan",
    "row_to_edge",
    "row_to_node",
    "row_to_topology",
]
