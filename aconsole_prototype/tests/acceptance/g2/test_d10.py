from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from infrastructure.persistence.migrations.state import downgrade, upgrade

_CONTROL_PATH = "pkg/control.py"
_CONTROL_FILE = (
    _CONTROL_PATH,
    "python",
    "interface-control",
    "body-control",
    12,
    2.5,
    1_700_000_001_001,
)
_PRIOR = (
    "approvals",
    "async_jobs",
    "code_edges",
    "code_files",
    "code_symbols",
    "concept_documents",
    "concept_links",
    "concept_revisions",
    "files_fts",
    "gate_receipts",
    "handovers",
    "kb_edges",
    "kb_nodes",
    "node_attempts",
    "node_step_blocks",
    "obscura_remote_threads",
    "plan_edges",
    "plan_inbox",
    "plan_nodes",
    "plan_topologies",
    "quality_runs",
    "search_cache",
    "search_cache_fts",
    "session_approval_rules",
    "session_messages",
    "work_sessions",
)
_INDEX = "idx_token_usage_project_time"
_DUPLICATE_FINGERPRINT = "UNIQUE constraint failed: token_usage_events.event_fingerprint"
_BAD_SOURCE = "CHECK constraint failed: ck_token_usage_events_source"
_NEGATIVE_COUNTER = "CHECK constraint failed: ck_token_usage_events_fresh_input_tokens"
_INSERT_CODE_FILE = " ".join(
    (
        "INSERT INTO code_files (",
        "path, language, interface_hash, body_hash, loc, complexity_cc,",
        "last_indexed_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_CODE_FILE = " ".join(
    (
        "SELECT path, language, interface_hash, body_hash, loc, complexity_cc,",
        "last_indexed_epoch_ms FROM code_files WHERE path = ?",
    )
)
_INSERT_EVENT = " ".join(
    (
        "INSERT INTO token_usage_events (",
        "event_id, event_fingerprint, project_id, work_session_id, plan_id,",
        "plan_node_id, attempt_no, tab_id, agent_kind, model_name, source,",
        "fresh_input_tokens, cache_read_tokens, cache_write_tokens,",
        "output_tokens, mcp_calls, mcp_bytes, cost_usd_est,",
        "recorded_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_EVENTS = " ".join(
    (
        "SELECT event_id, event_fingerprint, project_id, work_session_id, plan_id,",
        "plan_node_id, attempt_no, tab_id, agent_kind, model_name, source,",
        "fresh_input_tokens, cache_read_tokens, cache_write_tokens,",
        "output_tokens, mcp_calls, mcp_bytes, cost_usd_est,",
        "recorded_at_epoch_ms FROM token_usage_events",
        "ORDER BY recorded_at_epoch_ms, event_id",
    )
)
_LOOKUP = " ".join(
    (
        "SELECT event_id FROM token_usage_events",
        "WHERE project_id = ? AND recorded_at_epoch_ms >= ?",
        "ORDER BY recorded_at_epoch_ms, event_id",
    )
)
_QUERY_PLAN = f"EXPLAIN QUERY PLAN {_LOOKUP}"
_CATALOG = " ".join(
    (
        "SELECT name, sql FROM sqlite_master",
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        "ORDER BY name",
    )
)


@dataclass(frozen=True, slots=True)
class _Event:
    event_id: str
    event_fingerprint: str
    project_id: str
    work_session_id: str | None
    plan_id: str | None
    plan_node_id: str | None
    attempt_no: int | None
    tab_id: str
    agent_kind: str
    model_name: str
    source: str
    fresh_input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    mcp_calls: int
    mcp_bytes: int
    cost_usd_est: float | None
    recorded_at_epoch_ms: int


_EVENT = _Event(
    event_id="evt-usage-1",
    event_fingerprint="fp-same-provider-event",
    project_id="prj_d10",
    work_session_id="ses-d10",
    plan_id="plan-d10",
    plan_node_id="node-d10",
    attempt_no=2,
    tab_id="tab-d10",
    agent_kind="opencode",
    model_name="deepseek-v4.1-flash",
    source="hook",
    fresh_input_tokens=100,
    cache_read_tokens=25,
    cache_write_tokens=10,
    output_tokens=40,
    mcp_calls=3,
    mcp_bytes=1_024,
    cost_usd_est=0.0042,
    recorded_at_epoch_ms=1_700_000_001_101,
)
_DUPLICATE = _Event(
    event_id="evt-usage-2",
    event_fingerprint=_EVENT.event_fingerprint,
    project_id="prj_d10",
    work_session_id="ses-d10",
    plan_id="plan-d10",
    plan_node_id="node-d10",
    attempt_no=2,
    tab_id="tab-other",
    agent_kind="opencode",
    model_name="deepseek-v4.1-flash",
    source="statusline",
    fresh_input_tokens=100,
    cache_read_tokens=25,
    cache_write_tokens=10,
    output_tokens=40,
    mcp_calls=3,
    mcp_bytes=1_024,
    cost_usd_est=0.0042,
    recorded_at_epoch_ms=1_700_000_001_102,
)
_SECOND = _Event(
    event_id="evt-usage-3",
    event_fingerprint="fp-second-provider-event",
    project_id="prj_d10",
    work_session_id=None,
    plan_id=None,
    plan_node_id=None,
    attempt_no=None,
    tab_id="tab-d10",
    agent_kind="codex",
    model_name="gpt-5.2-codex",
    source="usage_log",
    fresh_input_tokens=0,
    cache_read_tokens=0,
    cache_write_tokens=0,
    output_tokens=7,
    mcp_calls=0,
    mcp_bytes=0,
    cost_usd_est=None,
    recorded_at_epoch_ms=1_700_000_001_103,
)
_NEGATIVE = _Event(
    event_id="evt-usage-negative",
    event_fingerprint="fp-negative",
    project_id="prj_d10",
    work_session_id=None,
    plan_id=None,
    plan_node_id=None,
    attempt_no=None,
    tab_id="tab-d10",
    agent_kind="opencode",
    model_name="deepseek-v4.1-flash",
    source="mcp",
    fresh_input_tokens=-1,
    cache_read_tokens=0,
    cache_write_tokens=0,
    output_tokens=0,
    mcp_calls=0,
    mcp_bytes=0,
    cost_usd_est=None,
    recorded_at_epoch_ms=1_700_000_001_104,
)
_BAD_SOURCE_EVENT = _Event(
    event_id="evt-usage-bad-source",
    event_fingerprint="fp-bad-source",
    project_id="prj_d10",
    work_session_id=None,
    plan_id=None,
    plan_node_id=None,
    attempt_no=None,
    tab_id="tab-d10",
    agent_kind="cursor",
    model_name="cursor-fast",
    source="file_tail",
    fresh_input_tokens=0,
    cache_read_tokens=0,
    cache_write_tokens=0,
    output_tokens=0,
    mcp_calls=0,
    mcp_bytes=0,
    cost_usd_est=None,
    recorded_at_epoch_ms=1_700_000_001_105,
)


@dataclass(frozen=True, slots=True)
class _Column:
    name: str
    type_name: str
    notnull: int
    default: str | None
    pk: int


_COLUMNS = (
    _Column("event_id", "TEXT", 1, None, 1),
    _Column("event_fingerprint", "TEXT", 1, None, 0),
    _Column("project_id", "TEXT", 1, None, 0),
    _Column("work_session_id", "TEXT", 0, None, 0),
    _Column("plan_id", "TEXT", 0, None, 0),
    _Column("plan_node_id", "TEXT", 0, None, 0),
    _Column("attempt_no", "INTEGER", 0, None, 0),
    _Column("tab_id", "TEXT", 1, None, 0),
    _Column("agent_kind", "TEXT", 1, None, 0),
    _Column("model_name", "TEXT", 1, None, 0),
    _Column("source", "TEXT", 1, None, 0),
    _Column("fresh_input_tokens", "INTEGER", 1, "0", 0),
    _Column("cache_read_tokens", "INTEGER", 1, "0", 0),
    _Column("cache_write_tokens", "INTEGER", 1, "0", 0),
    _Column("output_tokens", "INTEGER", 1, "0", 0),
    _Column("mcp_calls", "INTEGER", 1, "0", 0),
    _Column("mcp_bytes", "INTEGER", 1, "0", 0),
    _Column("cost_usd_est", "REAL", 0, None, 0),
    _Column("recorded_at_epoch_ms", "INTEGER", 1, None, 0),
)


def test_revision_0006_deduplicates_telemetry_writes(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database, "0005")

    connection = _connect(database)
    try:
        _insert_code_file(connection, _CONTROL_FILE)
        connection.commit()
        assert _revision_num(connection) == "0005"
        assert _code_file(connection) == _CONTROL_FILE
        assert "token_usage_events" not in dict(_catalog(connection))
    finally:
        connection.close()

    upgrade(database, "0006")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0006"
        assert _code_file(connection) == _CONTROL_FILE
        assert _application_tables(connection) == tuple(sorted(_PRIOR + ("token_usage_events",)))
        _assert_telemetry_schema(connection)

        _insert_event(connection, _EVENT)
        connection.commit()
        assert _events(connection) == (_EVENT,)
        assert _index_is_used(connection)
        assert _code_file(connection) == _CONTROL_FILE

        _expect_error(
            connection,
            lambda: _insert_event(connection, _DUPLICATE),
            _DUPLICATE_FINGERPRINT,
        )
        assert _events(connection) == (_EVENT,)

        _insert_event(connection, _SECOND)
        connection.commit()
        assert _events(connection) == (_EVENT, _SECOND)

        _expect_error(
            connection,
            lambda: _insert_event(connection, _NEGATIVE),
            _NEGATIVE_COUNTER,
        )
        _expect_error(
            connection,
            lambda: _insert_event(connection, _BAD_SOURCE_EVENT),
            _BAD_SOURCE,
        )
        assert _events(connection) == (_EVENT, _SECOND)
        assert _revision_num(connection) == "0006"
        assert _code_file(connection) == _CONTROL_FILE
        assert _foreign_key_check(connection) == ()
    finally:
        connection.close()

    downgrade(database, "0005")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0005"
        assert "token_usage_events" not in dict(_catalog(connection))
        assert _code_file(connection) == _CONTROL_FILE
        assert _foreign_key_check(connection) == ()
    finally:
        connection.close()

    upgrade(database, "0006")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0006"
        assert _code_file(connection) == _CONTROL_FILE
        assert _events(connection) == ()
        _assert_telemetry_schema(connection)

        _insert_event(connection, _EVENT)
        connection.commit()
        assert _events(connection) == (_EVENT,)
        _expect_error(
            connection,
            lambda: _insert_event(connection, _DUPLICATE),
            _DUPLICATE_FINGERPRINT,
        )
        assert _events(connection) == (_EVENT,)
        assert _code_file(connection) == _CONTROL_FILE
        assert _revision_num(connection) == "0006"
    finally:
        connection.close()


def _assert_telemetry_schema(connection: sqlite3.Connection) -> None:
    sql = dict(_catalog(connection))["token_usage_events"]
    assert "STRICT" in sql
    assert _strict(connection, "token_usage_events") == 1
    assert _columns(connection, "token_usage_events") == _COLUMNS
    assert _primary_key(connection, "token_usage_events") == ("event_id",)
    assert _unique_keys(connection, "token_usage_events") == (("event_fingerprint",),)
    assert _foreign_keys(connection, "token_usage_events") == ()
    assert _index_columns(connection, _INDEX) == (
        "project_id",
        "recorded_at_epoch_ms",
        "event_id",
    )
    compact = _compact(sql)
    assert "event_fingerprint TEXT NOT NULL" in compact
    assert "UNIQUE (event_fingerprint)" in compact
    sources = "source IN ('hook', 'statusline', 'usage_log', 'step_submit', 'mcp', 'obscura')"
    assert sources in compact
    for counter in (
        "fresh_input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "output_tokens",
        "mcp_calls",
        "mcp_bytes",
    ):
        assert f"{counter} >= 0" in compact


def _index_is_used(connection: sqlite3.Connection) -> bool:
    for row in _rows(connection, _QUERY_PLAN, (_EVENT.project_id, 0)):
        if len(row) != 4 or not isinstance(row[3], str):
            raise AssertionError("query plan row")
        if _INDEX in row[3]:
            return True
    return False


def _expect_error(
    connection: sqlite3.Connection,
    action: Callable[[], None],
    message: str,
) -> None:
    try:
        action()
    except sqlite3.IntegrityError as exc:
        found = str(exc)
    else:
        raise AssertionError(message)
    connection.rollback()
    assert found == message


def _insert_code_file(
    connection: sqlite3.Connection,
    row: tuple[str, str, str, str, int, float, int],
) -> None:
    _ = connection.execute(_INSERT_CODE_FILE, row)


def _insert_event(connection: sqlite3.Connection, row: _Event) -> None:
    _ = connection.execute(
        _INSERT_EVENT,
        (
            row.event_id,
            row.event_fingerprint,
            row.project_id,
            row.work_session_id,
            row.plan_id,
            row.plan_node_id,
            row.attempt_no,
            row.tab_id,
            row.agent_kind,
            row.model_name,
            row.source,
            row.fresh_input_tokens,
            row.cache_read_tokens,
            row.cache_write_tokens,
            row.output_tokens,
            row.mcp_calls,
            row.mcp_bytes,
            row.cost_usd_est,
            row.recorded_at_epoch_ms,
        ),
    )


def _code_file(
    connection: sqlite3.Connection,
) -> tuple[str, str, str, str, int, float, int] | None:
    row = _row(connection, _SELECT_CODE_FILE, (_CONTROL_PATH,))
    if row is None or len(row) != 7:
        return None
    path, language, interface_hash, body_hash, loc, complexity_cc, indexed = row
    if (
        not isinstance(path, str)
        or not isinstance(language, str)
        or not isinstance(interface_hash, str)
        or not isinstance(body_hash, str)
        or not isinstance(loc, int)
        or not isinstance(complexity_cc, int | float)
        or not isinstance(indexed, int)
    ):
        raise AssertionError("code file row")
    return (path, language, interface_hash, body_hash, loc, float(complexity_cc), indexed)


def _events(connection: sqlite3.Connection) -> tuple[_Event, ...]:
    found: list[_Event] = []
    for row in _rows(connection, _SELECT_EVENTS):
        if len(row) != 19:
            raise AssertionError("event row")
        ints = (row[11], row[12], row[13], row[14], row[15], row[16], row[18])
        if any(not isinstance(value, int) for value in ints):
            raise AssertionError("event counters")
        found.append(
            _Event(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _optional_text(row[3]),
                _optional_text(row[4]),
                _optional_text(row[5]),
                _optional_int(row[6]),
                _text(row[7]),
                _text(row[8]),
                _text(row[9]),
                _text(row[10]),
                _int(row[11]),
                _int(row[12]),
                _int(row[13]),
                _int(row[14]),
                _int(row[15]),
                _int(row[16]),
                _optional_real(row[17]),
                _int(row[18]),
            )
        )
    return tuple(found)


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    _ = connection.execute("PRAGMA foreign_keys = ON")
    if _cell(connection, "PRAGMA foreign_keys") != 1:
        connection.close()
        raise AssertionError("foreign keys")
    return connection


def _application_tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(name for name, _sql in _catalog(connection) if name != "alembic_version")


def _columns(connection: sqlite3.Connection, table: str) -> tuple[_Column, ...]:
    if table != "token_usage_events":
        raise AssertionError(table)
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


def _primary_key(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    ranked = sorted(
        (column.pk, column.name) for column in _columns(connection, table) if column.pk > 0
    )
    return tuple(name for _pk, name in ranked)


def _unique_keys(connection: sqlite3.Connection, table: str) -> tuple[tuple[str, ...], ...]:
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


def _foreign_keys(connection: sqlite3.Connection, table: str) -> tuple[tuple[object, ...], ...]:
    return _rows(connection, f"PRAGMA foreign_key_list('{table}')")


def _index_columns(connection: sqlite3.Connection, index_name: str) -> tuple[str, ...]:
    if not index_name.isidentifier():
        raise AssertionError(index_name)
    ranked: list[tuple[int, str]] = []
    for row in _rows(connection, f"PRAGMA index_info('{index_name}')"):
        if len(row) < 3 or not isinstance(row[0], int) or not isinstance(row[2], str):
            raise AssertionError(index_name)
        ranked.append((row[0], row[2]))
    ranked.sort()
    return tuple(name for _seq, name in ranked)


def _strict(connection: sqlite3.Connection, table: str) -> int:
    value = _cell(connection, "SELECT strict FROM pragma_table_list WHERE name = ?", (table,))
    if not isinstance(value, int):
        raise AssertionError(table)
    return value


def _foreign_key_check(connection: sqlite3.Connection) -> tuple[tuple[object, ...], ...]:
    return _rows(connection, "PRAGMA foreign_key_check")


def _revision_num(connection: sqlite3.Connection) -> str:
    rows = _rows(connection, "SELECT version_num FROM alembic_version")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], str):
        raise AssertionError("revision")
    return rows[0][0]


def _compact(sql: str) -> str:
    return " ".join(sql.split())


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise AssertionError(value)
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return _text(value)


def _int(value: object) -> int:
    if not isinstance(value, int):
        raise AssertionError(value)
    return value


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    return _int(value)


def _optional_real(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise AssertionError(value)
    return float(value)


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
        if len(row) != 2 or not isinstance(row[0], str):
            raise AssertionError("schema row")
        if row[0].startswith(("search_cache_fts_", "files_fts_")):
            continue
        if not isinstance(row[1], str):
            raise AssertionError(row[0])
        found.append((row[0], row[1]))
    return tuple(found)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
