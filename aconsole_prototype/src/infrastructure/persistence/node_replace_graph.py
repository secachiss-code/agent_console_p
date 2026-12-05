"""Graph guards for one H07 node replacement.

The replacement is validated as a complete candidate graph: every edge endpoint
must resolve to a stored node or the fresh replacement, the dependency edges
must stay acyclic, and the parent forest must stay acyclic as well. A self-loop
created by remapping an old edge therefore raises the canonical ``PLAN_CYCLE``
before any row is written.
"""

from __future__ import annotations

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.graph.graph_algorithms import GraphAlgorithms
from infrastructure.persistence.node_replace_support import invalid


def validate_graph(
    plan: PlanAggregate,
    new_node: PlanNode,
    edges: tuple[PlanEdge, ...],
) -> None:
    """Reject unknown endpoints, dependency cycles, and parent cycles."""
    nodes = (*plan.nodes, new_node)
    known = {node.node_id for node in nodes}
    endpoints = {edge.src_node_id for edge in edges} | {edge.dst_node_id for edge in edges}
    unknown = sorted(endpoints - known)
    if unknown:
        invalid(
            "replacement edge references a node outside the plan",
            check="edge_endpoint",
            unknown=tuple(unknown),
        )
    key_by_id = {node.node_id: node.node_key for node in nodes}
    node_keys = tuple(key_by_id[node.node_id] for node in nodes)
    key_edges = [(key_by_id[edge.src_node_id], key_by_id[edge.dst_node_id]) for edge in edges]
    GraphAlgorithms.validate_acyclic_tarjan(node_keys, key_edges)
    parent_edges: list[tuple[str, str]] = []
    for node in nodes:
        parent = node.parent_node_id
        if parent is None:
            continue
        parent_key = key_by_id.get(parent)
        if parent_key is None:
            invalid("replacement parent points outside the plan", check="parent_key")
        parent_edges.append((parent_key, node.node_key))
    GraphAlgorithms.validate_acyclic_tarjan(node_keys, parent_edges)


__all__ = ["validate_graph"]
