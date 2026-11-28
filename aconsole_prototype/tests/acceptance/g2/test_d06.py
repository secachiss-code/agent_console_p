from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from domain.enums.domain_enums import AttemptStatus, L2StepCursor, NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade

_PLAN_TABLES = (
    "plan_topologies",
    "plan_nodes",
    "plan_edges",
    "node_attempts",
    "node_step_blocks",
    "gate_receipts",
    "plan_inbox",
)
_APPLICATION = (
    "gate_receipts",
    "handovers",
    "node_attempts",
    "node_step_blocks",
    "plan_edges",
    "plan_inbox",
    "plan_nodes",
    "plan_topologies",
    "work_sessions",
)
_KEPT = ("work_sessions", "handovers")
_DUPLICATE_ATTEMPT = "UNIQUE constraint failed: node_attempts.node_id, node_attempts.attempt_no"
_PLAN_ID = "pln_min"
_NODE_ID = "nod_min"
_INSERT_SESSION = " ".join(
    (
        "INSERT INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_SESSION = " ".join(
    (
        "SELECT session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms",
        "FROM work_sessions WHERE session_id = ?",
    )
)
_INSERT_PLAN = " ".join(
    (
        "INSERT INTO plan_topologies (",
        "plan_id, project_id, title, phase, created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_NODE = " ".join(
    (
        "INSERT INTO plan_nodes (",
        "node_id, plan_id, node_key, level, title, status,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_ATTEMPT = " ".join(
    (
        "INSERT INTO node_attempts (",
        "attempt_id, node_id, attempt_no, base_oid, contract_sha256, status,",
        "started_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_ATTEMPTS = " ".join(
    (
        "SELECT attempt_id, node_id, attempt_no FROM node_attempts",
        "ORDER BY attempt_no, attempt_id",
    )
)
_CATALOG = " ".join(
    (
        "SELECT name, sql FROM sqlite_master",
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        "ORDER BY name",
    )
)


@dataclass(frozen=True, slots=True)
class _Session:
    session_id: str
    project_id: str
    title: str
    worktree_path: str
    status: str
    writer_tab_id: str | None
    workspace_removed: int
    is_isolated_worker: int
    base_ref_oid: str | None
    active_node_id: str | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int


_SESSION = _Session(
    session_id="s",
    project_id="prj_s",
    title="Session s",
    worktree_path="/work/s",
    status="archived",
    writer_tab_id="tab_s",
    workspace_removed=1,
    is_isolated_worker=1,
    base_ref_oid="abc123base",
    active_node_id="nod_control",
    created_at_epoch_ms=1_700_000_000_010,
    updated_at_epoch_ms=1_700_000_000_090,
)


@dataclass(frozen=True, slots=True)
class _Column:
    name: str
    type_name: str
    notnull: int
    default: str | None
    pk: int


@dataclass(frozen=True, slots=True)
class _ForeignKey:
    column: str
    refers_table: str
    refers_column: str
    on_delete: str


def test_upgrade_keeps_session_and_rejects_duplicate_attempt(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database, "0001")
    connection = _connect(database)
    try:
        _insert_session(connection)
        stored = _session(connection)
        assert stored == _SESSION
        assert _revision(connection) == "0001"
        kept = _table_sql(connection, _KEPT)
    finally:
        connection.close()

    upgrade(database, "0002")

    connection = _connect(database)
    try:
        assert _revision(connection) == "0002"
        assert _application_tables(connection) == _APPLICATION
        assert _session(connection) == stored
        assert _table_sql(connection, _KEPT) == kept
        _assert_plan_schema(connection)
        _insert_plan_and_node(connection)
        _insert_attempt(connection, "att_1", 1)
        connection.commit()
        assert _attempts(connection) == (("att_1", _NODE_ID, 1),)
        _expect_duplicate_attempt(connection)
        assert _attempts(connection) == (("att_1", _NODE_ID, 1),)
        _insert_attempt(connection, "att_2", 2)
        connection.commit()
        assert _attempts(connection) == (
            ("att_1", _NODE_ID, 1),
            ("att_2", _NODE_ID, 2),
        )
    finally:
        connection.close()


def _assert_plan_schema(connection: sqlite3.Connection) -> None:
    sql = dict(_catalog(connection))
    for name in _PLAN_TABLES:
        assert "STRICT" in sql[name]
        assert _strict(connection, name) == 1
    _assert_topologies(connection, sql["plan_topologies"])
    _assert_nodes(connection, sql["plan_nodes"])
    _assert_edges(connection, sql["plan_edges"])
    _assert_attempts(connection, sql["node_attempts"])
    _assert_blocks(connection, sql["node_step_blocks"])
    _assert_receipts(connection, sql["gate_receipts"])
    _assert_inbox(connection, sql["plan_inbox"])


def _assert_topologies(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "plan_topologies")
    assert _names(connection, "plan_topologies") == (
        "plan_id",
        "project_id",
        "title",
        "phase",
        "baseline_nodes",
        "gross_added",
        "growth_limit_ratio",
        "contract_sha256",
        "gates_sha256",
        "frozen_at_epoch_ms",
        "created_at_epoch_ms",
        "updated_at_epoch_ms",
    )
    assert _quoted_in(sql, "phase") == tuple(item.value for item in TopologyPhase)
    assert columns["baseline_nodes"] == _Column("baseline_nodes", "INTEGER", 1, "0", 0)
    assert columns["gross_added"] == _Column("gross_added", "INTEGER", 1, "0", 0)
    assert columns["growth_limit_ratio"] == _Column("growth_limit_ratio", "REAL", 1, "0.20", 0)
    assert columns["contract_sha256"] == _Column("contract_sha256", "TEXT", 0, None, 0)
    assert columns["gates_sha256"] == _Column("gates_sha256", "TEXT", 0, None, 0)
    assert _primary_key(connection, "plan_topologies") == ("plan_id",)
    assert _unique_keys(connection, "plan_topologies") == ()
    assert _foreign_keys(connection, "plan_topologies") == ()


def _assert_nodes(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "plan_nodes")
    assert _names(connection, "plan_nodes") == (
        "node_id",
        "plan_id",
        "parent_node_id",
        "node_key",
        "level",
        "title",
        "description",
        "paths_json",
        "artifact_paths_json",
        "invariants",
        "gate_profile_json",
        "status",
        "review_required",
        "max_attempts",
        "attempts_used",
        "priority",
        "lease_id",
        "fence",
        "lease_tab_id",
        "lease_expires_at_epoch_ms",
        "accepted_commit_oid",
        "accepted_report_ref",
        "superseded_by_node_id",
        "model_override",
        "created_at_epoch_ms",
        "updated_at_epoch_ms",
    )
    assert "level IN (0, 1)" in _compact(sql)
    assert _quoted_in(sql, "status") == tuple(item.value for item in NodeStatus)
    assert columns["level"] == _Column("level", "INTEGER", 1, None, 0)
    assert columns["paths_json"] == _Column("paths_json", "TEXT", 1, "'[]'", 0)
    assert columns["artifact_paths_json"] == _Column("artifact_paths_json", "TEXT", 1, "'[]'", 0)
    assert columns["fence"] == _Column("fence", "INTEGER", 1, "0", 0)
    assert columns["max_attempts"] == _Column("max_attempts", "INTEGER", 1, "4", 0)
    assert columns["attempts_used"] == _Column("attempts_used", "INTEGER", 1, "0", 0)
    assert columns["lease_expires_at_epoch_ms"] == _Column(
        "lease_expires_at_epoch_ms",
        "INTEGER",
        1,
        "0",
        0,
    )
    for name in (
        "lease_id",
        "lease_tab_id",
        "accepted_commit_oid",
        "accepted_report_ref",
        "superseded_by_node_id",
    ):
        assert columns[name].type_name == "TEXT"
        assert columns[name].notnull == 0
    assert _primary_key(connection, "plan_nodes") == ("node_id",)
    assert _unique_keys(connection, "plan_nodes") == (("plan_id", "node_key"),)
    assert _foreign_keys(connection, "plan_nodes") == (
        _ForeignKey("parent_node_id", "plan_nodes", "node_id", "CASCADE"),
        _ForeignKey("plan_id", "plan_topologies", "plan_id", "CASCADE"),
    )


def _assert_edges(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "plan_edges")
    assert _names(connection, "plan_edges") == ("src_node_id", "dst_node_id", "kind")
    assert _quoted_in(sql, "kind") == ("blocks", "informs")
    assert columns["kind"] == _Column("kind", "TEXT", 1, "'blocks'", 0)
    assert _primary_key(connection, "plan_edges") == ("src_node_id", "dst_node_id")
    assert _unique_keys(connection, "plan_edges") == ()
    assert _foreign_keys(connection, "plan_edges") == (
        _ForeignKey("dst_node_id", "plan_nodes", "node_id", "CASCADE"),
        _ForeignKey("src_node_id", "plan_nodes", "node_id", "CASCADE"),
    )


def _assert_attempts(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "node_attempts")
    assert _names(connection, "node_attempts") == (
        "attempt_id",
        "node_id",
        "attempt_no",
        "base_oid",
        "contract_sha256",
        "status",
        "checkpoint_oid",
        "failure_reason",
        "started_at_epoch_ms",
        "ended_at_epoch_ms",
    )
    assert "attempt_no BETWEEN 1 AND 4" in _compact(sql)
    assert _quoted_in(sql, "status") == tuple(item.value for item in AttemptStatus)
    assert columns["attempt_no"] == _Column("attempt_no", "INTEGER", 1, None, 0)
    assert columns["base_oid"] == _Column("base_oid", "TEXT", 1, None, 0)
    assert columns["checkpoint_oid"] == _Column("checkpoint_oid", "TEXT", 0, None, 0)
    assert _primary_key(connection, "node_attempts") == ("attempt_id",)
    assert _unique_keys(connection, "node_attempts") == (("node_id", "attempt_no"),)
    assert _foreign_keys(connection, "node_attempts") == (
        _ForeignKey("node_id", "plan_nodes", "node_id", "CASCADE"),
    )


def _assert_blocks(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "node_step_blocks")
    assert _names(connection, "node_step_blocks") == (
        "block_id",
        "attempt_id",
        "seq",
        "step",
        "prev_block_hash",
        "contract_sha256",
        "delta_sha256",
        "receipt_id",
        "diff_stat",
        "created_at_epoch_ms",
    )
    assert _quoted_in(sql, "step") == tuple(item.value for item in L2StepCursor)
    for name in ("prev_block_hash", "contract_sha256", "delta_sha256"):
        assert columns[name] == _Column(name, "TEXT", 1, None, 0)
    assert _primary_key(connection, "node_step_blocks") == ("block_id",)
    assert _unique_keys(connection, "node_step_blocks") == (("attempt_id", "seq"),)
    assert _foreign_keys(connection, "node_step_blocks") == (
        _ForeignKey("attempt_id", "node_attempts", "attempt_id", "CASCADE"),
    )


def _assert_receipts(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "gate_receipts")
    assert _names(connection, "gate_receipts") == (
        "receipt_id",
        "attempt_id",
        "tier",
        "verified_commit_oid",
        "state_hash",
        "passed",
        "output_log",
        "created_at_epoch_ms",
    )
    assert "tier IN (1, 2, 3)" in _compact(sql)
    assert "passed IN (0, 1)" in _compact(sql)
    assert columns["tier"] == _Column("tier", "INTEGER", 1, None, 0)
    assert columns["verified_commit_oid"] == _Column("verified_commit_oid", "TEXT", 1, None, 0)
    assert columns["state_hash"] == _Column("state_hash", "TEXT", 1, None, 0)
    assert columns["passed"] == _Column("passed", "INTEGER", 1, None, 0)
    assert columns["output_log"] == _Column("output_log", "TEXT", 1, "''", 0)
    assert _primary_key(connection, "gate_receipts") == ("receipt_id",)
    assert _unique_keys(connection, "gate_receipts") == ()
    assert _foreign_keys(connection, "gate_receipts") == (
        _ForeignKey("attempt_id", "node_attempts", "attempt_id", "CASCADE"),
    )


def _assert_inbox(connection: sqlite3.Connection, sql: str) -> None:
    columns = _by_name(connection, "plan_inbox")
    assert _names(connection, "plan_inbox") == (
        "inbox_id",
        "plan_id",
        "node_id",
        "kind",
        "message",
        "resolved",
        "created_at_epoch_ms",
    )
    assert _quoted_in(sql, "kind") == (
        "escalation",
        "attempts_exhausted",
        "scope_request",
        "review_needed",
    )
    assert "resolved IN (0, 1)" in _compact(sql)
    assert columns["message"] == _Column("message", "TEXT", 1, None, 0)
    assert columns["resolved"] == _Column("resolved", "INTEGER", 1, "0", 0)
    assert columns["node_id"] == _Column("node_id", "TEXT", 0, None, 0)
    assert _primary_key(connection, "plan_inbox") == ("inbox_id",)
    assert _unique_keys(connection, "plan_inbox") == ()
    assert _foreign_keys(connection, "plan_inbox") == (
        _ForeignKey("plan_id", "plan_topologies", "plan_id", "CASCADE"),
    )


def _expect_duplicate_attempt(connection: sqlite3.Connection) -> None:
    """Same node and attempt_no, different attempt_id: the primary key stays free."""
    try:
        _insert_attempt(connection, "att_dup", 1)
    except sqlite3.IntegrityError as exc:
        assert str(exc) == _DUPLICATE_ATTEMPT
        connection.rollback()
        return
    raise AssertionError("duplicate attempt_no was inserted")


def _insert_session(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        _INSERT_SESSION,
        (
            _SESSION.session_id,
            _SESSION.project_id,
            _SESSION.title,
            _SESSION.worktree_path,
            _SESSION.status,
            _SESSION.writer_tab_id,
            _SESSION.workspace_removed,
            _SESSION.is_isolated_worker,
            _SESSION.base_ref_oid,
            _SESSION.active_node_id,
            _SESSION.created_at_epoch_ms,
            _SESSION.updated_at_epoch_ms,
        ),
    )
    connection.commit()


def _insert_plan_and_node(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        _INSERT_PLAN,
        (_PLAN_ID, _SESSION.project_id, "Plan", "draft", 10, 10),
    )
    _ = connection.execute(
        _INSERT_NODE,
        (_NODE_ID, _PLAN_ID, "root", 0, "Node", "pending", 10, 10),
    )
    connection.commit()


def _insert_attempt(connection: sqlite3.Connection, attempt_id: str, attempt_no: int) -> None:
    _ = connection.execute(
        _INSERT_ATTEMPT,
        (attempt_id, _NODE_ID, attempt_no, "oid_base", "sha_contract", "running", 10),
    )


def _attempts(connection: sqlite3.Connection) -> tuple[tuple[str, str, int], ...]:
    found: list[tuple[str, str, int]] = []
    for row in _rows(connection, _SELECT_ATTEMPTS):
        if len(row) != 3:
            raise AssertionError("attempt row")
        attempt_id, node_id, attempt_no = row
        if not isinstance(attempt_id, str) or not isinstance(node_id, str):
            raise AssertionError("attempt id")
        if not isinstance(attempt_no, int):
            raise AssertionError("attempt number")
        found.append((attempt_id, node_id, attempt_no))
    return tuple(found)


def _session(connection: sqlite3.Connection) -> _Session:
    row = _row(connection, _SELECT_SESSION, (_SESSION.session_id,))
    if row is None or len(row) != 12:
        raise AssertionError("missing session s")
    created_at, updated_at = row[10], row[11]
    removed, isolated = row[6], row[7]
    if not isinstance(created_at, int) or not isinstance(updated_at, int):
        raise AssertionError("session clock")
    if not isinstance(removed, int) or not isinstance(isolated, int):
        raise AssertionError("session flags")
    return _Session(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        _text(row[4]),
        _optional_text(row[5]),
        removed,
        isolated,
        _optional_text(row[8]),
        _optional_text(row[9]),
        created_at,
        updated_at,
    )


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    _ = connection.execute("PRAGMA foreign_keys = ON")
    if _cell(connection, "PRAGMA foreign_keys") != 1:
        connection.close()
        raise AssertionError("foreign keys")
    return connection


def _table_sql(connection: sqlite3.Connection, names: tuple[str, ...]) -> tuple[str, ...]:
    catalog = dict(_catalog(connection))
    return tuple(catalog[name] for name in names)


def _application_tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(name for name, _sql in _catalog(connection) if name != "alembic_version")


def _names(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    return tuple(column.name for column in _columns(connection, table))


def _by_name(connection: sqlite3.Connection, table: str) -> dict[str, _Column]:
    return {column.name: column for column in _columns(connection, table)}


def _primary_key(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    ranked = sorted(
        (column.pk, column.name) for column in _columns(connection, table) if column.pk > 0
    )
    return tuple(name for _pk, name in ranked)


def _quoted_in(sql: str, column: str) -> tuple[str, ...]:
    compact = _compact(sql)
    marker = f"{column} IN ("
    start = compact.find(marker)
    if start < 0:
        raise AssertionError(marker)
    start += len(marker)
    end = compact.find(")", start)
    if end < 0:
        raise AssertionError(column)
    found: list[str] = []
    for piece in compact[start:end].split(","):
        item = piece.strip()
        if len(item) < 2 or item[0] != "'" or item[-1] != "'":
            raise AssertionError(item)
        found.append(item[1:-1])
    return tuple(found)


def _compact(sql: str) -> str:
    return " ".join(sql.split())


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


def _foreign_keys(connection: sqlite3.Connection, table: str) -> tuple[_ForeignKey, ...]:
    _require_table(table)
    found: list[_ForeignKey] = []
    for row in _rows(connection, f"PRAGMA foreign_key_list('{table}')"):
        if len(row) < 7:
            raise AssertionError(table)
        refers_table, column, refers_column, on_delete = row[2], row[3], row[4], row[6]
        if (
            not isinstance(refers_table, str)
            or not isinstance(column, str)
            or not isinstance(refers_column, str)
            or not isinstance(on_delete, str)
        ):
            raise AssertionError(table)
        found.append(_ForeignKey(column, refers_table, refers_column, on_delete))
    found.sort(key=_foreign_key_column)
    return tuple(found)


def _foreign_key_column(item: _ForeignKey) -> str:
    return item.column


def _unique_keys(connection: sqlite3.Connection, table: str) -> tuple[tuple[str, ...], ...]:
    _require_table(table)
    found: list[tuple[str, ...]] = []
    for index in _rows(connection, f"PRAGMA index_list('{table}')"):
        if len(index) < 4 or index[2] != 1 or index[3] != "u":
            continue
        index_name = index[1]
        if not isinstance(index_name, str) or not index_name.isidentifier():
            raise AssertionError(index_name)
        ranked: list[tuple[int, str]] = []
        for info in _rows(connection, f"PRAGMA index_info('{index_name}')"):
            if len(info) < 3 or not isinstance(info[0], int) or not isinstance(info[2], str):
                raise AssertionError(index_name)
            ranked.append((info[0], info[2]))
        ranked.sort()
        found.append(tuple(name for _seq, name in ranked))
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


def _require_table(table: str) -> None:
    if table not in _APPLICATION:
        raise AssertionError(table)


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise AssertionError(value)
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return _text(value)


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


def _catalog(connection: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for row in _rows(connection, _CATALOG):
        if len(row) != 2 or not isinstance(row[0], str) or not isinstance(row[1], str):
            raise AssertionError("schema row")
        found.append((row[0], row[1]))
    return tuple(found)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
