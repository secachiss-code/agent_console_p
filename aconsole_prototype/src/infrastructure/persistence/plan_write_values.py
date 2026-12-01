"""Bind a plan aggregate to the D18 insert statements."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from infrastructure.persistence.plan_validation import int_flag


def topology_values(
    plan: PlanAggregate,
    project_id: str,
    now_ms: int,
) -> tuple[object, ...]:
    created = plan.created_at_epoch_ms or now_ms
    updated = plan.updated_at_epoch_ms or now_ms
    return (
        plan.topology.plan_id,
        project_id,
        plan.topology.title,
        plan.topology.phase.value,
        plan.topology.baseline_nodes,
        plan.topology.gross_added,
        plan.topology.growth_limit_ratio,
        plan.topology.contract_sha256,
        plan.topology.gates_sha256,
        plan.frozen_at_epoch_ms,
        created,
        updated,
        plan.topology.draft_revision,
    )


def node_values(node: PlanNode, now_ms: int) -> tuple[object, ...]:
    payload = None if node.gate_profile is None else _gate_payload(node.gate_profile)
    return (
        node.node_id,
        node.plan_id,
        node.parent_node_id,
        node.node_key,
        node.level,
        node.title,
        node.description,
        JsonSerializer.dumps([str(item) for item in node.paths]),
        JsonSerializer.dumps([str(item) for item in node.artifact_paths]),
        node.invariants,
        payload,
        node.status.value,
        int_flag(node.review_required),
        node.max_attempts,
        node.attempts_used,
        node.priority,
        node.lease_id,
        node.fence,
        node.lease_tab_id,
        int(round(node.lease_expires_at * 1000.0)),
        node.accepted_commit_oid,
        node.accepted_report_ref,
        node.superseded_by_node_id,
        node.model_override,
        node.created_at_epoch_ms or now_ms,
        node.updated_at_epoch_ms or now_ms,
        node.version,
        node.lease_boot_id,
    )


def edge_values(edge: PlanEdge) -> tuple[object, ...]:
    return (edge.src_node_id, edge.dst_node_id, edge.kind)


def _gate_payload(profile: Mapping[str, Sequence[str]]) -> str:
    payload: dict[str, JsonValue] = {}
    for key, argv in profile.items():
        payload[str(key)] = [str(item) for item in argv]
    return JsonSerializer.dumps(payload)
