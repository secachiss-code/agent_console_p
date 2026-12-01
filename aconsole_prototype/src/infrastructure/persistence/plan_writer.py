"""Write one D18 plan aggregate inside the caller's transaction."""

from __future__ import annotations

import sqlite3
from collections import deque
from collections.abc import Sequence

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from infrastructure.persistence.plan_queries import all_rows
from infrastructure.persistence.plan_sql import (
    DELETE_NODE,
    DELETE_PLAN_EDGES,
    SAVE_EDGE,
    SAVE_NODE,
    SAVE_TOPOLOGY,
    SELECT_NODE_IDS,
)
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_write_values import (
    edge_values,
    node_values,
    topology_values,
)

_EDGE_KINDS = ("blocks", "informs")


def save_plan(
    connection: sqlite3.Connection,
    plan: PlanAggregate,
    project_id: str | None = None,
) -> None:
    """Upsert ``plan`` without committing; the caller's transaction is final."""
    project = plan.project_id if project_id is None else project_id
    if not project:
        raise sqlite3.IntegrityError("plan graph.project_id must be text")
    if plan.project_id and plan.project_id != project:
        raise sqlite3.IntegrityError("plan graph belongs to another project")
    ordered = _ordered_nodes(plan.nodes, plan.topology.plan_id)
    edges = _checked_edges(plan.edges, plan.nodes)
    stamp = now_ms()
    _write_one(connection, SAVE_TOPOLOGY, topology_values(plan, project, stamp))
    for node in ordered:
        _write_one(connection, SAVE_NODE, node_values(node, stamp))
    plan_id = plan.topology.plan_id
    _ = connection.execute(DELETE_PLAN_EDGES, (plan_id, plan_id)).close()
    _delete_stale_nodes(connection, plan_id, ordered)
    for edge in edges:
        _write_one(connection, SAVE_EDGE, edge_values(edge))


def save_topology(
    connection: sqlite3.Connection,
    plan: PlanAggregate,
    project_id: str | None = None,
) -> None:
    """Upsert only the topology row; the stored frozen graph stays untouched."""
    project = plan.project_id if project_id is None else project_id
    if not project:
        raise sqlite3.IntegrityError("plan topology.project_id must be text")
    if plan.project_id and plan.project_id != project:
        raise sqlite3.IntegrityError("plan topology belongs to another project")
    _write_one(connection, SAVE_TOPOLOGY, topology_values(plan, project, now_ms()))


def _ordered_nodes(nodes: Sequence[PlanNode], plan_id: str) -> list[PlanNode]:
    by_id: dict[str, PlanNode] = {}
    children: dict[str | None, list[PlanNode]] = {}
    for node in nodes:
        if node.plan_id != plan_id:
            raise sqlite3.IntegrityError("plan graph.node plan_id belongs to another plan")
        if node.node_id in by_id:
            raise sqlite3.IntegrityError("plan graph.node_id is duplicated")
        by_id[node.node_id] = node
    for node in nodes:
        parent = node.parent_node_id
        if parent == node.node_id or (parent is not None and parent not in by_id):
            raise sqlite3.IntegrityError("plan graph.parent_node_id points outside plan")
        children.setdefault(parent, []).append(node)
    queue: deque[PlanNode] = deque(sorted(children.get(None, []), key=lambda node: node.node_id))
    ordered: list[PlanNode] = []
    while queue:
        node = queue.popleft()
        ordered.append(node)
        queue.extend(sorted(children.get(node.node_id, []), key=lambda item: item.node_id))
    if len(ordered) != len(nodes):
        raise sqlite3.IntegrityError("plan graph.parent_node_id forms a cycle")
    return ordered


def _checked_edges(edges: Sequence[PlanEdge], nodes: Sequence[PlanNode]) -> list[PlanEdge]:
    ids = {node.node_id for node in nodes}
    seen: set[tuple[str, str]] = set()
    checked: list[PlanEdge] = []
    for edge in edges:
        if edge.src_node_id not in ids or edge.dst_node_id not in ids:
            raise sqlite3.IntegrityError("plan graph.endpoint points outside plan")
        if edge.kind not in _EDGE_KINDS:
            raise sqlite3.IntegrityError("plan graph.kind has an unknown value")
        key = (edge.src_node_id, edge.dst_node_id)
        if key in seen:
            raise sqlite3.IntegrityError("plan graph.endpoint duplicates another edge")
        seen.add(key)
        checked.append(edge)
    checked.sort(key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    return checked


def _delete_stale_nodes(
    connection: sqlite3.Connection,
    plan_id: str,
    nodes: Sequence[PlanNode],
) -> None:
    desired = {node.node_id for node in nodes}
    existing = all_rows(connection, SELECT_NODE_IDS, (plan_id,))
    for row in existing:
        if len(row) != 1 or not isinstance(row[0], str):
            raise sqlite3.IntegrityError("plan_nodes.node_id must be text")
        node_id = row[0]
        if node_id not in desired:
            _ = connection.execute(DELETE_NODE, (plan_id, node_id)).close()


def _write_one(connection: sqlite3.Connection, sql: str, values: tuple[object, ...]) -> None:
    cursor = connection.execute(sql, values)
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    if changed != 1:
        raise sqlite3.IntegrityError("plan graph row belongs to another project")


__all__ = ["save_plan", "save_topology"]
