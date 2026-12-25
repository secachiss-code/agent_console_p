"""Settings and snapshot reads used by the daemon's selected workspace."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import time_ns
from typing import TypeGuard

from contracts.snapshot_dto import NodeSnapshot, SessionSnapshot
from domain.entities.work_session import WorkSession
from infrastructure.persistence.project_db_registry import STATE_DB_NAME
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.project_state_location import (
    project_state_path,
    state_dir_for,
)
from infrastructure.persistence.session_create_support import session_snapshot
from infrastructure.persistence.session_repository import row_to_session_fields
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool


def register_root(
    settings: ProjectRegistryQuery, requested: Path, settings_path: Path | None = None,
) -> str:
    """Register ``requested``; its state database goes next to ``settings_path``."""
    root = requested.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("ACONSOLE_PROJECT_ROOT must name a directory")
    project_id = _derived_id(root)
    now = time_ns() // 1_000_000
    state_dir = state_dir_for(settings_path)
    state = (
        root / STATE_DB_NAME if state_dir is None else project_state_path(state_dir, project_id)
    )
    with closing(settings.execute(
        """INSERT INTO projects_registry
        (project_id, display_name, root_path, state_db_path, is_active,
        last_opened_at_epoch_ms, created_at_epoch_ms) VALUES (?, ?, ?, ?, 1, ?, ?)
        ON CONFLICT(root_path) DO UPDATE SET
        state_db_path = excluded.state_db_path, is_active = 1,
        last_opened_at_epoch_ms = excluded.last_opened_at_epoch_ms RETURNING project_id""",
        (project_id, root.name or str(root), str(root), str(state), now, now),
    )) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if not _is_row(row) or len(row) != 1 or not isinstance(row[0], str):
        raise RuntimeError("project registry returned no project id")
    return row[0]


def project_id_for(settings: ProjectRegistryQuery, root: Path) -> str:
    """The id ``register_root`` returns for a resolved ``root``, without registering it."""
    with closing(settings.execute(
        "SELECT project_id FROM projects_registry WHERE root_path = ?", (str(root),),
    )) as cursor:
        row: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if _is_row(row) and len(row) == 1 and isinstance(row[0], str):
        return row[0]
    return _derived_id(root)


def _derived_id(root: Path) -> str:
    return "prj_" + sha256(bytes(root)).hexdigest()[:24]


def list_profiles(settings: ProjectRegistryQuery) -> tuple[str, ...]:
    query = "SELECT agent_id FROM agent_profiles ORDER BY agent_id"
    with closing(settings.execute(query)) as cursor:
        rows: object = cursor.fetchall()
    return tuple(_profile(row) for row in _rows(rows))


def list_sessions(pool: SqliteReadPool, project_id: str) -> tuple[SessionSnapshot, ...]:
    query = (
        "SELECT session_id, project_id, title, worktree_path, status, writer_tab_id, "
        "workspace_removed, is_isolated_worker, base_ref_oid, profile_id "
        "FROM work_sessions WHERE project_id = ? ORDER BY created_at_epoch_ms"
    )
    with pool.connection() as connection, closing(connection.execute(
        query, (project_id,),
    )) as cursor:
        rows: object = cursor.fetchall()
    return tuple(session_snapshot(WorkSession(**row_to_session_fields(row[:-1])),
                                  str(row[-1] or "")) for row in _rows(rows))


def _rows(value: object) -> tuple[tuple[object, ...], ...]:
    if not isinstance(value, list):
        raise ValueError("registry did not return rows")
    result: list[tuple[object, ...]] = []
    for row in value:  # pyright: ignore[reportUnknownVariableType]
        if not _is_row(row):  # pyright: ignore[reportUnknownArgumentType]
            raise ValueError("registry returned an invalid row")
        result.append(row)
    return tuple(result)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _profile(row: tuple[object, ...]) -> str:
    if len(row) != 1 or not isinstance(row[0], str):
        raise ValueError("agent profile is not readable")
    return row[0]


def list_nodes(pool: SqliteReadPool, project_id: str) -> tuple[NodeSnapshot, ...]:
    query = """
        SELECT n.node_id, n.node_key, n.status, n.fence
        FROM plan_nodes AS n JOIN plan_topologies AS p ON p.plan_id = n.plan_id
        WHERE p.project_id = ? ORDER BY p.plan_id, n.node_key
    """
    with (
        pool.connection() as connection,
        closing(connection.execute(query, (project_id,))) as cursor,
    ):
        rows: object = cursor.fetchall()
    return tuple(_node(row) for row in _rows(rows))


def _node(row: tuple[object, ...]) -> NodeSnapshot:
    node_id, key, status, fence = row
    if not (
        isinstance(node_id, str) and isinstance(key, str)
        and isinstance(status, str) and isinstance(fence, int)
    ):
        raise ValueError("project returned an unreadable node")
    return NodeSnapshot(node_id=node_id, node_key=key, status=status, fence=fence)
