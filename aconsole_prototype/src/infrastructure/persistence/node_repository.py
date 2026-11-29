"""Compare-and-set one plan node state by stored version.

``save_if_version`` resolves the plan inside the project scope selected by
D15, then runs one conditional UPDATE keyed by ``node_id``, ``plan_id``,
``version`` and, for a lease-bound transition, the fence held by the caller.
A stale version or fence changes zero rows, which lets the caller treat the
write as a no-op or turn it into the typed conflict from
``save_if_version_or_conflict``. The version grows by exactly one in the same
statement, so two writers that start from the same version produce one new
row version and one zero-row result.

Lease and attempt fields of a claim are appended by the use case in the same
writer callback; this repository only performs the guarded state transition.
"""

from __future__ import annotations

import sqlite3
from typing import final

from domain.entities.plan_node import PlanNode
from infrastructure.persistence.node_version_ops import (
    apply_version_update,
    current_state,
    lease_fence,
    node_version_conflict,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def save_if_version(
    conn: sqlite3.Connection,
    project_id: str,
    node: PlanNode,
    expected_version: int,
    *,
    expected_fence: int | None = None,
) -> int:
    """Update ``node`` only while its stored version equals ``expected_version``.

    Returns ``1`` when the row changed and ``0`` when the version, fence, or
    node id did not match. A lease-bound write (``node.lease_id`` is set) also
    requires the stored ``fence`` to equal ``node.fence``; ``expected_fence``
    overrides that value when the caller already generated the next fence.
    The caller's transaction is reused when one is open, otherwise the
    conditional update owns a ``BEGIN IMMEDIATE`` / ``COMMIT`` pair.
    """
    owned = not conn.in_transaction
    if owned:
        conn.execute("BEGIN IMMEDIATE").close()
    try:
        affected = apply_version_update(conn, project_id, node, expected_version, expected_fence)
    except BaseException:
        if owned and conn.in_transaction:
            conn.execute("ROLLBACK").close()
        raise
    if owned:
        try:
            conn.execute("COMMIT").close()
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK").close()
            raise
    return affected


def save_if_version_or_conflict(
    conn: sqlite3.Connection,
    project_id: str,
    node: PlanNode,
    expected_version: int,
    *,
    expected_fence: int | None = None,
) -> int:
    """Run ``save_if_version`` and raise a typed conflict on zero rows."""
    affected = save_if_version(
        conn,
        project_id,
        node,
        expected_version,
        expected_fence=expected_fence,
    )
    if affected == 1:
        return affected
    current = current_state(conn, node.node_id, node.plan_id)
    node_version_conflict(
        node.node_id,
        expected_version,
        None if current is None else current[0],
        expected_fence=lease_fence(node, expected_fence),
        current_fence=None if current is None else current[1],
    )


def update_node_where_version_matches(
    conn: sqlite3.Connection,
    project_id: str,
    node: PlanNode,
    expected_version: int,
    *,
    expected_fence: int | None = None,
) -> int:
    """Compatibility name for the D19 conditional update."""
    return save_if_version(
        conn,
        project_id,
        node,
        expected_version,
        expected_fence=expected_fence,
    )


@final
class NodeRepository:
    """A D19 facade for direct callers and the serialized project writer."""

    def save_if_version(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        node: PlanNode,
        expected_version: int,
        *,
        expected_fence: int | None = None,
    ) -> int:
        return save_if_version(
            conn,
            project_id,
            node,
            expected_version,
            expected_fence=expected_fence,
        )

    async def save_if_version_async(
        self,
        writer: SqliteWriterThread,
        project_id: str,
        node: PlanNode,
        expected_version: int,
        *,
        expected_fence: int | None = None,
    ) -> int:
        def operation(connection: sqlite3.Connection) -> int:
            return save_if_version(
                connection,
                project_id,
                node,
                expected_version,
                expected_fence=expected_fence,
            )

        return await writer.submit(operation)

    def save_or_conflict(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        node: PlanNode,
        expected_version: int,
        *,
        expected_fence: int | None = None,
    ) -> int:
        return save_if_version_or_conflict(
            conn,
            project_id,
            node,
            expected_version,
            expected_fence=expected_fence,
        )

    async def save_or_conflict_async(
        self,
        writer: SqliteWriterThread,
        project_id: str,
        node: PlanNode,
        expected_version: int,
        *,
        expected_fence: int | None = None,
    ) -> int:
        def operation(connection: sqlite3.Connection) -> int:
            return save_if_version_or_conflict(
                connection,
                project_id,
                node,
                expected_version,
                expected_fence=expected_fence,
            )

        return await writer.submit(operation)


__all__ = [
    "NodeRepository",
    "node_version_conflict",
    "save_if_version",
    "save_if_version_or_conflict",
    "update_node_where_version_matches",
]
