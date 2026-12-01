"""Restore and save a frozen plan graph inside one project scope.

``load`` reads the topology, nodes, and edges inside one read transaction and
passes the rows to ``assemble_plan``. ``save`` writes the topology first, then
the FK-dependent nodes and edges on the caller's connection. The caller owns
the transaction boundary, so a failure on the last edge rolls every earlier
write back to the original graph.
"""

from __future__ import annotations

import sqlite3
from typing import final

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from infrastructure.persistence.plan_mappers import (
    assemble_plan,
    row_to_edge,
    row_to_node,
    row_to_topology,
)
from infrastructure.persistence.plan_queries import all_rows, one
from infrastructure.persistence.plan_sql import (
    SELECT_EDGES,
    SELECT_NODES,
    SELECT_TOPOLOGY,
)
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.plan_write_values import (
    edge_values,
    node_values,
    topology_values,
)
from infrastructure.persistence.plan_writer import save_plan
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def load_plan(
    connection: sqlite3.Connection,
    project_id: str,
    plan_id: str,
) -> PlanAggregate | None:
    """Read one plan by both ids, or return ``None`` when it is absent."""
    owned = not connection.in_transaction
    if owned:
        _ = connection.execute("BEGIN").close()
    try:
        topology_row = one(connection, SELECT_TOPOLOGY, (plan_id, project_id))
        if topology_row is None:
            if owned:
                _ = connection.execute("COMMIT").close()
            return None
        node_rows = all_rows(connection, SELECT_NODES, (plan_id,))
        edge_rows = all_rows(connection, SELECT_EDGES, (plan_id, plan_id))
        plan = assemble_plan(topology_row, node_rows, edge_rows)
    except BaseException:
        if owned and connection.in_transaction:
            _ = connection.execute("ROLLBACK").close()
        raise
    if owned and connection.in_transaction:
        _ = connection.execute("COMMIT").close()
    return plan


def load_topology(
    connection: sqlite3.Connection,
    project_id: str,
    plan_id: str,
) -> PlanAggregate | None:
    """Read only the plan topology row, without loading its nodes or edges."""
    topology_row = one(connection, SELECT_TOPOLOGY, (plan_id, project_id))
    if topology_row is None:
        return None
    return assemble_plan(topology_row, (), ())


@final
class PlanRepository:
    """A project-scoped reader with an explicitly supplied write connection."""

    def __init__(self, source: object = None, *alternates: object) -> None:
        self._source: sqlite3.Connection | SqliteReadPool = _reader(source, alternates)

    def load(self, project_id: str, plan_id: str) -> PlanAggregate | None:
        if isinstance(self._source, sqlite3.Connection):
            return load_plan(self._source, project_id, plan_id)
        with self._source.connection() as connection:
            return load_plan(connection, project_id, plan_id)

    def get(self, project_id: str, plan_id: str) -> PlanAggregate | None:
        return self.load(project_id, plan_id)

    def save(
        self,
        connection: sqlite3.Connection,
        plan: PlanAggregate,
        project_id: str | None = None,
    ) -> None:
        save_plan(connection, plan, project_id)

    async def save_async(
        self,
        writer: SqliteWriterThread,
        plan: PlanAggregate,
        project_id: str | None = None,
    ) -> None:
        def operation(connection: sqlite3.Connection) -> None:
            save_plan(connection, plan, project_id)

        _ = await writer.submit(operation)


PlanGraphRepository = PlanRepository
SqlitePlanRepository = PlanRepository
FrozenPlanRepository = PlanRepository


def _reader(
    first: object,
    alternates: tuple[object, ...],
) -> sqlite3.Connection | SqliteReadPool:
    connection: sqlite3.Connection | None = None
    for candidate in (first, *alternates):
        if isinstance(candidate, SqliteReadPool):
            return candidate
        if isinstance(candidate, sqlite3.Connection) and connection is None:
            connection = candidate
    if connection is not None:
        return connection
    raise TypeError("PlanRepository needs a connection or read pool")


__all__ = [
    "FrozenPlanRepository",
    "PlanAggregate",
    "PlanEdge",
    "PlanGraphRepository",
    "PlanRepository",
    "SqlitePlanRepository",
    "assemble_plan",
    "edge_values",
    "load_plan",
    "load_topology",
    "node_values",
    "now_ms",
    "row_to_edge",
    "row_to_node",
    "row_to_topology",
    "save_plan",
    "topology_values",
]
