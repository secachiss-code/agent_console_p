"""Read confirmed plan and concept records for the selected project."""

from __future__ import annotations

from contextlib import closing
from sqlite3 import Connection


def rows(connection: Connection, sql: str, *params: str) -> tuple[dict[str, object], ...]:
    with closing(connection.execute(sql, params)) as cursor:
        names = tuple(column[0] for column in cursor.description)
        values: list[tuple[object, ...]] = cursor.fetchall()
        return tuple(dict(zip(names, row, strict=True)) for row in values)


def plans(connection: Connection, project: str, plan: str | None) -> dict[str, object]:
    choices = rows(connection, """
        SELECT plan_id AS id, title FROM plan_topologies WHERE project_id = ?
        ORDER BY updated_at_epoch_ms DESC, plan_id LIMIT 100
    """, project)
    selected = plan if plan is not None else (choices[0]["id"] if choices else None)
    if not isinstance(selected, str):
        return {"choices": choices, "data": None}
    topology = rows(connection, """
        SELECT plan_id, title, phase FROM plan_topologies WHERE project_id = ? AND plan_id = ?
    """, project, selected)
    if not topology:
        return {"choices": choices, "data": None}
    nodes = rows(connection, """
        SELECT node_id, node_key, level, title, status, parent_node_id,
               superseded_by_node_id, accepted_commit_oid, accepted_report_ref,
               attempts_used, max_attempts
        FROM plan_nodes WHERE plan_id = ? ORDER BY node_key
    """, selected)
    edges = rows(connection, """
        SELECT e.src_node_id, e.dst_node_id, e.kind FROM plan_edges AS e
        JOIN plan_nodes AS n ON n.node_id = e.src_node_id WHERE n.plan_id = ?
        ORDER BY e.src_node_id, e.dst_node_id
    """, selected)
    return {"choices": choices, "selected": selected,
            "data": {**topology[0], "nodes": nodes, "edges": edges}}


def concepts(connection: Connection, project: str) -> tuple[dict[str, object], ...]:
    return rows(connection, """
        SELECT slug AS id, title, current_revision AS revision
        FROM concept_documents WHERE project_id = ? ORDER BY title, slug LIMIT 100
    """, project)
