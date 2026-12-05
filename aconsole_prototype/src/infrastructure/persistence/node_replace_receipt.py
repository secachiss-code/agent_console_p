"""Public receipt construction for one H07 node replacement."""

from __future__ import annotations

from application.use_cases.replace_node_dto import ReplacementReceipt
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode


def receipt(
    plan: PlanAggregate,
    old: PlanNode,
    new: PlanNode,
    edges: tuple[PlanEdge, ...],
    stamp: int,
) -> ReplacementReceipt:
    """Build the public receipt from the committed in-memory graph."""
    topology = plan.topology
    return ReplacementReceipt(
        plan_id=plan.plan_id,
        old_node_id=old.node_id,
        new_node_id=new.node_id,
        old_node_key=old.node_key,
        new_node_key=new.node_key,
        old_status=old.status,
        new_status=new.status,
        baseline_nodes=topology.baseline_nodes,
        gross_added=topology.gross_added,
        growth_limit_ratio=topology.growth_limit_ratio,
        old_attempts_used=old.attempts_used,
        new_attempts_used=new.attempts_used,
        old_fence=old.fence,
        new_fence=new.fence,
        edge_pairs=tuple((edge.src_node_id, edge.dst_node_id) for edge in edges),
        replaced_at_epoch_ms=stamp,
        version=new.version,
    )


__all__ = ["receipt"]
