from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from infrastructure.persistence.migrations.settings import upgrade
from infrastructure.persistence.settings_connection import open_settings_connection

_APPLICATION = (
    "agent_profiles",
    "projects_registry",
    "quota_snapshots",
    "runtime_targets",
    "system_settings",
)
_KEY = "corr'ect-key"


@dataclass(frozen=True, slots=True)
class _Column:
    name: str
    type_name: str
    notnull: int
    default: str | None
    pk: int


@dataclass(frozen=True, slots=True)
class _Project:
    project_id: str
    display_name: str
    root_path: str
    state_db_path: str
    detected_stacks_json: str
    default_policy: str
    is_active: int
    last_opened_at_epoch_ms: int
    created_at_epoch_ms: int


_PROJECT = _Project(
    project_id="prj_control",
    display_name="Control",
    root_path="/work/control",
    state_db_path="/work/control/state.db",
    detected_stacks_json="[]",
    default_policy="ask",
    is_active=0,
    last_opened_at_epoch_ms=1_700_000_000_000,
    created_at_epoch_ms=1_700_000_000_001,
)

_COLUMNS: dict[str, tuple[_Column, ...]] = {
    "system_settings": (
        _Column("key", "TEXT", 1, None, 1),
        _Column("rev", "INTEGER", 1, "1", 0),
        _Column("value_json", "TEXT", 1, None, 0),
        _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
    ),
    "projects_registry": (
        _Column("project_id", "TEXT", 1, None, 1),
        _Column("display_name", "TEXT", 1, None, 0),
        _Column("root_path", "TEXT", 1, None, 0),
        _Column("state_db_path", "TEXT", 1, None, 0),
        _Column("detected_stacks_json", "TEXT", 1, "'[]'", 0),
        _Column("default_policy", "TEXT", 1, "'ask'", 0),
        _Column("is_active", "INTEGER", 1, "0", 0),
        _Column("last_opened_at_epoch_ms", "INTEGER", 1, None, 0),
        _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
    ),
    "agent_profiles": (
        _Column("agent_id", "TEXT", 1, None, 1),
        _Column("display_name", "TEXT", 1, None, 0),
        _Column("command_path", "TEXT", 1, None, 0),
        _Column("default_target_id", "TEXT", 1, None, 0),
        _Column("default_model", "TEXT", 0, None, 0),
        _Column("env_vars_encrypted", "BLOB", 0, None, 0),
        _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
    ),
    "runtime_targets": (
        _Column("target_id", "TEXT", 1, None, 1),
        _Column("kind", "TEXT", 1, None, 0),
        _Column("container_name", "TEXT", 0, None, 0),
        _Column("isolated_home_path", "TEXT", 0, None, 0),
        _Column("allow_network", "INTEGER", 1, None, 0),
        _Column("extra_flags_json", "TEXT", 1, "'[]'", 0),
    ),
    "quota_snapshots": (
        _Column("provider_id", "TEXT", 1, None, 1),
        _Column("window_kind", "TEXT", 1, None, 2),
        _Column("utilization_pct", "REAL", 1, None, 0),
        _Column("window_start_epoch_ms", "INTEGER", 0, None, 0),
        _Column("resets_at_epoch_ms", "INTEGER", 0, None, 0),
        _Column("source", "TEXT", 1, None, 0),
        _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
    ),
}

_CHECKS = {
    "projects_registry": ("CHECK (is_active IN (0, 1))",),
    "runtime_targets": (
        "CHECK (kind IN ('podman', 'distrobox', 'bwrap', 'host'))",
        "CHECK (allow_network IN (0, 1))",
    ),
}
_INSERT_PROJECT = " ".join(
    (
        "INSERT INTO projects_registry",
        "(project_id, display_name, root_path, state_db_path,",
        "last_opened_at_epoch_ms, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_PROJECT = " ".join(
    (
        "SELECT project_id, display_name, root_path, state_db_path,",
        "detected_stacks_json, default_policy, is_active,",
        "last_opened_at_epoch_ms, created_at_epoch_ms",
        "FROM projects_registry WHERE project_id = ?",
    )
)
_CATALOG = " ".join(
    (
        "SELECT name, sql FROM sqlite_master",
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        "ORDER BY name",
    )
)


def test_second_upgrade_keeps_the_registry_row_under_sqlcipher(tmp_path: Path) -> None:
    database = tmp_path / "settings.db"
    upgrade(database, _KEY, "0001")

    connection = open_settings_connection(database, _KEY)
    try:
        catalog = _catalog(connection)
        assert _application_tables(catalog) == _APPLICATION
        assert _revision(connection) == "0001"
        _assert_shape(connection, catalog)
        for name in _APPLICATION:
            assert _count(connection, name) == 0
        _insert_control(connection)
        stored = _project(connection)
        assert stored == _PROJECT
        schema_version = _schema_version(connection)
        sealed = _catalog(connection)
    finally:
        connection.close()

    upgrade(database, _KEY, "0001")

    connection = open_settings_connection(database, _KEY)
    try:
        assert _schema_version(connection) == schema_version
        assert _catalog(connection) == sealed
        assert _revision(connection) == "0001"
        assert _project(connection) == stored
        _assert_control_constraints(connection)
    finally:
        connection.close()

    _assert_plain_sqlite_cannot_read(database)


def _assert_shape(
    connection: sqlite3.Connection,
    catalog: tuple[tuple[str, str], ...],
) -> None:
    sql_by_name = dict(catalog)
    for name in _APPLICATION:
        sql = sql_by_name[name]
        assert "STRICT" in sql
        assert _strict(connection, name) == 1
        assert _columns(connection, name) == _COLUMNS[name]
        compact = " ".join(sql.split())
        for check in _CHECKS.get(name, ()):
            assert check in compact
    assert _unique_keys(connection, "projects_registry") == (("root_path",),)
    for name in _APPLICATION:
        if name != "projects_registry":
            assert _unique_keys(connection, name) == ()


def _assert_control_constraints(connection: sqlite3.Connection) -> None:
    _expect_integrity(
        connection,
        _INSERT_PROJECT,
        (
            "prj_other",
            "Other",
            _PROJECT.root_path,
            "/work/other/state.db",
            2,
            2,
        ),
    )
    _expect_integrity(
        connection,
        "UPDATE projects_registry SET is_active = 2 WHERE project_id = ?",
        (_PROJECT.project_id,),
    )
    _expect_integrity(
        connection,
        "UPDATE projects_registry SET display_name = ? WHERE project_id = ?",
        (b"\x00not-text", _PROJECT.project_id),
    )
    assert _count(connection, "projects_registry") == 1
    assert _project(connection) == _PROJECT


def _expect_integrity(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...],
) -> None:
    try:
        _ = connection.execute(sql, params)
    except Exception as exc:
        if exc.__class__.__name__ != "IntegrityError":
            raise
        return
    raise AssertionError("expected IntegrityError")


def _insert_control(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        _INSERT_PROJECT,
        (
            _PROJECT.project_id,
            _PROJECT.display_name,
            _PROJECT.root_path,
            _PROJECT.state_db_path,
            _PROJECT.last_opened_at_epoch_ms,
            _PROJECT.created_at_epoch_ms,
        ),
    )
    connection.commit()


def _project(connection: sqlite3.Connection) -> _Project:
    row = _row(connection, _SELECT_PROJECT, (_PROJECT.project_id,))
    if row is None or len(row) != 9:
        raise AssertionError("missing control project")
    project_id, display_name, root_path, state_db_path = row[0], row[1], row[2], row[3]
    stacks, policy, active, opened, created = row[4], row[5], row[6], row[7], row[8]
    if (
        not isinstance(project_id, str)
        or not isinstance(display_name, str)
        or not isinstance(root_path, str)
        or not isinstance(state_db_path, str)
        or not isinstance(stacks, str)
        or not isinstance(policy, str)
        or not isinstance(active, int)
        or not isinstance(opened, int)
        or not isinstance(created, int)
    ):
        raise AssertionError("control project column type")
    return _Project(
        project_id,
        display_name,
        root_path,
        state_db_path,
        stacks,
        policy,
        active,
        opened,
        created,
    )


def _assert_plain_sqlite_cannot_read(path: Path) -> None:
    assert not path.read_bytes().startswith(b"SQLite format 3")
    plain = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            _ = plain.execute("SELECT name FROM sqlite_master").fetchall()
    finally:
        plain.close()


def _application_tables(catalog: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    return tuple(name for name, _sql in catalog if name != "alembic_version")


def _catalog(connection: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for row in _rows(connection, _CATALOG):
        if len(row) != 2 or not isinstance(row[0], str) or not isinstance(row[1], str):
            raise AssertionError("schema row")
        found.append((row[0], row[1]))
    return tuple(found)


def _columns(connection: sqlite3.Connection, table: str) -> tuple[_Column, ...]:
    _require_table(table)
    parsed: list[_Column] = []
    for row in _rows(connection, f"PRAGMA table_info('{table}')"):
        if len(row) < 6:
            raise AssertionError(table)
        name, type_name, notnull, default, pk = row[1], row[2], row[3], row[4], row[5]
        if (
            not isinstance(name, str)
            or not isinstance(type_name, str)
            or not isinstance(notnull, int)
            or not isinstance(pk, int)
            or not (default is None or isinstance(default, str))
        ):
            raise AssertionError(table)
        parsed.append(_Column(name, type_name, notnull, default, pk))
    return tuple(parsed)


def _unique_keys(connection: sqlite3.Connection, table: str) -> tuple[tuple[str, ...], ...]:
    _require_table(table)
    found: list[tuple[str, ...]] = []
    for index in _rows(connection, f"PRAGMA index_list('{table}')"):
        if len(index) < 4 or index[2] != 1 or index[3] != "u":
            continue
        index_name = index[1]
        if not isinstance(index_name, str) or not index_name.isidentifier():
            raise AssertionError(index_name)
        columns: list[str] = []
        for info in _rows(connection, f"PRAGMA index_info('{index_name}')"):
            if len(info) < 3 or not isinstance(info[2], str):
                raise AssertionError(index_name)
            columns.append(info[2])
        found.append(tuple(columns))
    return tuple(found)


def _strict(connection: sqlite3.Connection, table: str) -> int:
    _require_table(table)
    value = _cell(
        connection,
        "SELECT strict FROM pragma_table_list WHERE name = ?",
        (table,),
    )
    if not isinstance(value, int):
        raise AssertionError(table)
    return value


def _revision(connection: sqlite3.Connection) -> str:
    rows = _rows(connection, "SELECT version_num FROM alembic_version")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], str):
        raise AssertionError("revision")
    return rows[0][0]


def _schema_version(connection: sqlite3.Connection) -> int:
    value = _cell(connection, "PRAGMA schema_version")
    if not isinstance(value, int):
        raise AssertionError("schema_version")
    return value


def _count(connection: sqlite3.Connection, table: str) -> int:
    _require_table(table)
    queries = {
        "agent_profiles": "SELECT count(*) FROM agent_profiles",
        "projects_registry": "SELECT count(*) FROM projects_registry",
        "quota_snapshots": "SELECT count(*) FROM quota_snapshots",
        "runtime_targets": "SELECT count(*) FROM runtime_targets",
        "system_settings": "SELECT count(*) FROM system_settings",
    }
    value = _cell(connection, queries[table])
    if not isinstance(value, int):
        raise AssertionError(table)
    return value


def _require_table(table: str) -> None:
    if table not in _APPLICATION:
        raise AssertionError(table)


def _cell(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> object:
    row = _row(connection, sql, params)
    if row is None or len(row) == 0:
        raise AssertionError("missing row")
    return row[0]


def _row(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> tuple[object, ...] | None:
    return _cursor_row(connection.execute(sql, params))


def _rows(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> tuple[tuple[object, ...], ...]:
    cursor = connection.execute(sql, params)
    found: list[tuple[object, ...]] = []
    while True:
        item = _cursor_row(cursor)
        if item is None:
            return tuple(found)
        found.append(item)


def _cursor_row(cursor: sqlite3.Cursor) -> tuple[object, ...] | None:
    raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if raw is None:
        return None
    if not _is_row(raw):
        raise AssertionError("expected row")
    return raw


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
