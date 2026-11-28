from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus
from infrastructure.persistence.migrations.state import upgrade

_PRIOR = (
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
_APPLICATION = (
    "approvals",
    "gate_receipts",
    "handovers",
    "node_attempts",
    "node_step_blocks",
    "plan_edges",
    "plan_inbox",
    "plan_nodes",
    "plan_topologies",
    "session_approval_rules",
    "work_sessions",
)
_DUPLICATE_NONCE = "UNIQUE constraint failed: approvals.session_id, approvals.nonce"
_MISSING_SESSION = "FOREIGN KEY constraint failed"
_BAD_STATUS = "CHECK constraint failed: ck_approvals_status"
_BAD_BEHAVIOR = "CHECK constraint failed: ck_session_approval_rules_behavior"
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
        "plan_id, project_id, title, phase, baseline_nodes, gross_added,",
        "growth_limit_ratio, contract_sha256, gates_sha256, frozen_at_epoch_ms,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_PLAN = " ".join(
    (
        "SELECT plan_id, project_id, title, phase, baseline_nodes, gross_added,",
        "growth_limit_ratio, contract_sha256, gates_sha256, frozen_at_epoch_ms,",
        "created_at_epoch_ms, updated_at_epoch_ms",
        "FROM plan_topologies WHERE plan_id = ?",
    )
)
_INSERT_APPROVAL = " ".join(
    (
        "INSERT INTO approvals (",
        "approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
        "input_sha256, status, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_APPROVALS = " ".join(
    (
        "SELECT approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
        "input_sha256, risk_tags_json, status, resolved_by, created_at_epoch_ms,",
        "resolved_at_epoch_ms FROM approvals ORDER BY approval_id",
    )
)
_INSERT_RULE = " ".join(
    (
        "INSERT INTO session_approval_rules (",
        "rule_id, session_id, tab_id, tool_name, command_prefix, behavior,",
        "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_RULES = " ".join(
    (
        "SELECT rule_id, session_id, tab_id, tool_name, command_prefix, behavior,",
        "created_at_epoch_ms FROM session_approval_rules ORDER BY rule_id",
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


_S1 = _Session(
    session_id="s1",
    project_id="prj_s1",
    title="Session s1",
    worktree_path="/work/s1",
    status="active",
    writer_tab_id="tab-1a",
    workspace_removed=0,
    is_isolated_worker=0,
    base_ref_oid="oid-s1",
    active_node_id="nod_control",
    created_at_epoch_ms=1_700_000_000_001,
    updated_at_epoch_ms=1_700_000_000_011,
)
_S2 = _Session(
    session_id="s2",
    project_id="prj_s2",
    title="Session s2",
    worktree_path="/work/s2",
    status="archived",
    writer_tab_id=None,
    workspace_removed=1,
    is_isolated_worker=1,
    base_ref_oid=None,
    active_node_id=None,
    created_at_epoch_ms=1_700_000_000_002,
    updated_at_epoch_ms=1_700_000_000_022,
)


@dataclass(frozen=True, slots=True)
class _Plan:
    plan_id: str
    project_id: str
    title: str
    phase: str
    baseline_nodes: int
    gross_added: int
    growth_limit_ratio: float
    contract_sha256: str | None
    gates_sha256: str | None
    frozen_at_epoch_ms: int | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int


_PLAN = _Plan(
    plan_id="pln_control",
    project_id="prj_s1",
    title="Control plan",
    phase="frozen",
    baseline_nodes=7,
    gross_added=2,
    growth_limit_ratio=0.25,
    contract_sha256="sha_contract",
    gates_sha256="sha_gates",
    frozen_at_epoch_ms=1_700_000_000_100,
    created_at_epoch_ms=1_700_000_000_050,
    updated_at_epoch_ms=1_700_000_000_080,
)


@dataclass(frozen=True, slots=True)
class _Approval:
    approval_id: str
    session_id: str
    nonce: str
    tab_id: str
    tool_name: str
    command_summary: str
    input_sha256: str
    risk_tags_json: str
    status: str
    resolved_by: str | None
    created_at_epoch_ms: int
    resolved_at_epoch_ms: int | None


def _approval(
    approval_id: str,
    session_id: str,
    nonce: str,
    tab_id: str,
    digest: str,
    created_at_epoch_ms: int,
    status: str = ApprovalStatus.PENDING.value,
) -> _Approval:
    return _Approval(
        approval_id=approval_id,
        session_id=session_id,
        nonce=nonce,
        tab_id=tab_id,
        tool_name="shell",
        command_summary="git status",
        input_sha256=digest,
        risk_tags_json="[]",
        status=status,
        resolved_by=None,
        created_at_epoch_ms=created_at_epoch_ms,
        resolved_at_epoch_ms=None,
    )


_A1 = _approval("approval-1", "s1", "nonce-1", "tab-1a", "digest-1", 1_700_000_000_201)
_A2 = _approval("approval-2", "s1", "nonce-1", "tab-1b", "digest-1", 1_700_000_000_202)
_A3 = _approval("approval-3", "s2", "nonce-1", "tab-2a", "digest-1", 1_700_000_000_203)
_MISSING = _approval(
    "approval-missing",
    "s-missing",
    "nonce-missing",
    "tab-x",
    "digest-x",
    1_700_000_000_204,
)
_BAD_APPROVAL = _approval(
    "approval-bad-status",
    "s1",
    "nonce-status",
    "tab-1a",
    "digest-1",
    1_700_000_000_205,
    status="cancelled",
)


@dataclass(frozen=True, slots=True)
class _Rule:
    rule_id: str
    session_id: str
    tab_id: str
    tool_name: str
    command_prefix: str
    behavior: str
    created_at_epoch_ms: int


_ALLOW = _Rule(
    rule_id="rule-allow",
    session_id="s1",
    tab_id="tab-1a",
    tool_name="shell",
    command_prefix="git status",
    behavior=ApprovalDecision.ALLOW.value,
    created_at_epoch_ms=1_700_000_000_301,
)
_DENY = _Rule(
    rule_id="rule-deny",
    session_id="s1",
    tab_id="tab-1b",
    tool_name="shell",
    command_prefix="rm ",
    behavior=ApprovalDecision.DENY.value,
    created_at_epoch_ms=1_700_000_000_302,
)
_TIMEOUT_RULE = _Rule(
    rule_id="rule-timeout",
    session_id="s1",
    tab_id="tab-1a",
    tool_name="shell",
    command_prefix="git ",
    behavior=ApprovalDecision.TIMEOUT.value,
    created_at_epoch_ms=1_700_000_000_303,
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


_APPROVAL_COLUMNS = (
    _Column("approval_id", "TEXT", 1, None, 1),
    _Column("session_id", "TEXT", 1, None, 0),
    _Column("nonce", "TEXT", 1, None, 0),
    _Column("tab_id", "TEXT", 1, None, 0),
    _Column("tool_name", "TEXT", 1, None, 0),
    _Column("command_summary", "TEXT", 1, None, 0),
    _Column("input_sha256", "TEXT", 1, None, 0),
    _Column("risk_tags_json", "TEXT", 1, "'[]'", 0),
    _Column("status", "TEXT", 1, None, 0),
    _Column("resolved_by", "TEXT", 0, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
    _Column("resolved_at_epoch_ms", "INTEGER", 0, None, 0),
)
_RULE_COLUMNS = (
    _Column("rule_id", "TEXT", 1, None, 1),
    _Column("session_id", "TEXT", 1, None, 0),
    _Column("tab_id", "TEXT", 1, None, 0),
    _Column("tool_name", "TEXT", 1, None, 0),
    _Column("command_prefix", "TEXT", 1, None, 0),
    _Column("behavior", "TEXT", 1, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
)
_SESSION_FK = (_ForeignKey("session_id", "work_sessions", "session_id", "CASCADE"),)


def test_upgrade_keeps_plan_and_scopes_nonce_to_session(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database, "0002")
    connection = _connect(database)
    try:
        _insert_session(connection, _S1)
        _insert_session(connection, _S2)
        _insert_plan(connection)
        connection.commit()
        before_s1 = _session(connection, _S1.session_id)
        before_s2 = _session(connection, _S2.session_id)
        before_plan = _plan(connection)
        assert before_s1 == _S1
        assert before_s2 == _S2
        assert before_plan == _PLAN
        assert _revision(connection) == "0002"
        assert _count(connection, "SELECT COUNT(*) FROM work_sessions") == 2
        assert _count(connection, "SELECT COUNT(*) FROM plan_topologies") == 1
        prior_sql = _table_sql(connection, _PRIOR)
        assert "approvals" not in dict(_catalog(connection))
    finally:
        connection.close()

    upgrade(database, "0003")

    connection = _connect(database)
    try:
        assert _revision(connection) == "0003"
        assert _application_tables(connection) == _APPLICATION
        assert _table_sql(connection, _PRIOR) == prior_sql
        assert _session(connection, _S1.session_id) == before_s1
        assert _session(connection, _S2.session_id) == before_s2
        assert _plan(connection) == before_plan
        assert _count(connection, "SELECT COUNT(*) FROM work_sessions") == 2
        assert _count(connection, "SELECT COUNT(*) FROM plan_topologies") == 1
        _assert_keys(connection)
        kept_sql = _table_sql(connection, ("approvals", "session_approval_rules"))

        _insert_approval(connection, _A1)
        connection.commit()
        assert _approvals(connection) == (_A1,)

        _expect_error(connection, lambda: _insert_approval(connection, _A2), _DUPLICATE_NONCE)
        assert _approvals(connection) == (_A1,)

        _insert_approval(connection, _A3)
        connection.commit()
        assert _approvals(connection) == (_A1, _A3)

        _expect_error(connection, lambda: _insert_approval(connection, _MISSING), _MISSING_SESSION)
        assert _approvals(connection) == (_A1, _A3)

        _insert_rule(connection, _ALLOW)
        _insert_rule(connection, _DENY)
        connection.commit()
        assert _rules(connection) == (_ALLOW, _DENY)

        _expect_error(connection, lambda: _insert_approval(connection, _BAD_APPROVAL), _BAD_STATUS)
        _expect_error(connection, lambda: _insert_rule(connection, _TIMEOUT_RULE), _BAD_BEHAVIOR)
        assert _approvals(connection) == (_A1, _A3)
        assert _rules(connection) == (_ALLOW, _DENY)
    finally:
        connection.close()

    upgrade(database, "0003")

    connection = _connect(database)
    try:
        assert _revision(connection) == "0003"
        assert _table_sql(connection, _PRIOR) == prior_sql
        assert _table_sql(connection, ("approvals", "session_approval_rules")) == kept_sql
        assert _session(connection, _S1.session_id) == before_s1
        assert _session(connection, _S2.session_id) == before_s2
        assert _plan(connection) == before_plan
        assert _approvals(connection) == (_A1, _A3)
        assert _rules(connection) == (_ALLOW, _DENY)
    finally:
        connection.close()


def _assert_keys(connection: sqlite3.Connection) -> None:
    sql = dict(_catalog(connection))
    for name in ("approvals", "session_approval_rules"):
        assert "STRICT" in sql[name]
        assert _strict(connection, name) == 1
    assert _columns(connection, "approvals") == _APPROVAL_COLUMNS
    assert _columns(connection, "session_approval_rules") == _RULE_COLUMNS
    assert _quoted_in(sql["approvals"], "status") == tuple(item.value for item in ApprovalStatus)
    assert _quoted_in(sql["session_approval_rules"], "behavior") == (
        ApprovalDecision.ALLOW.value,
        ApprovalDecision.DENY.value,
    )
    assert _primary_key(connection, "approvals") == ("approval_id",)
    assert _primary_key(connection, "session_approval_rules") == ("rule_id",)
    assert _unique_keys(connection, "approvals") == (("session_id", "nonce"),)
    assert _unique_keys(connection, "session_approval_rules") == ()
    assert _foreign_keys(connection, "approvals") == _SESSION_FK
    assert _foreign_keys(connection, "session_approval_rules") == _SESSION_FK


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


def _insert_session(connection: sqlite3.Connection, row: _Session) -> None:
    _ = connection.execute(
        _INSERT_SESSION,
        (
            row.session_id,
            row.project_id,
            row.title,
            row.worktree_path,
            row.status,
            row.writer_tab_id,
            row.workspace_removed,
            row.is_isolated_worker,
            row.base_ref_oid,
            row.active_node_id,
            row.created_at_epoch_ms,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_plan(connection: sqlite3.Connection) -> None:
    row = _PLAN
    _ = connection.execute(
        _INSERT_PLAN,
        (
            row.plan_id,
            row.project_id,
            row.title,
            row.phase,
            row.baseline_nodes,
            row.gross_added,
            row.growth_limit_ratio,
            row.contract_sha256,
            row.gates_sha256,
            row.frozen_at_epoch_ms,
            row.created_at_epoch_ms,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_approval(connection: sqlite3.Connection, row: _Approval) -> None:
    _ = connection.execute(
        _INSERT_APPROVAL,
        (
            row.approval_id,
            row.session_id,
            row.nonce,
            row.tab_id,
            row.tool_name,
            row.command_summary,
            row.input_sha256,
            row.status,
            row.created_at_epoch_ms,
        ),
    )


def _insert_rule(connection: sqlite3.Connection, row: _Rule) -> None:
    _ = connection.execute(
        _INSERT_RULE,
        (
            row.rule_id,
            row.session_id,
            row.tab_id,
            row.tool_name,
            row.command_prefix,
            row.behavior,
            row.created_at_epoch_ms,
        ),
    )


def _approvals(connection: sqlite3.Connection) -> tuple[_Approval, ...]:
    found: list[_Approval] = []
    for row in _rows(connection, _SELECT_APPROVALS):
        if len(row) != 12:
            raise AssertionError("approval row")
        created_at, resolved_at = row[10], row[11]
        if not isinstance(created_at, int):
            raise AssertionError("approval clock")
        found.append(
            _Approval(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _text(row[3]),
                _text(row[4]),
                _text(row[5]),
                _text(row[6]),
                _text(row[7]),
                _text(row[8]),
                _optional_text(row[9]),
                created_at,
                _optional_int(resolved_at),
            )
        )
    return tuple(found)


def _rules(connection: sqlite3.Connection) -> tuple[_Rule, ...]:
    found: list[_Rule] = []
    for row in _rows(connection, _SELECT_RULES):
        if len(row) != 7 or not isinstance(row[6], int):
            raise AssertionError("rule row")
        found.append(
            _Rule(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _text(row[3]),
                _text(row[4]),
                _text(row[5]),
                row[6],
            )
        )
    return tuple(found)


def _session(connection: sqlite3.Connection, session_id: str) -> _Session:
    row = _row(connection, _SELECT_SESSION, (session_id,))
    if row is None or len(row) != 12:
        raise AssertionError(session_id)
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


def _plan(connection: sqlite3.Connection) -> _Plan:
    row = _row(connection, _SELECT_PLAN, (_PLAN.plan_id,))
    if row is None or len(row) != 12:
        raise AssertionError("control plan")
    baseline, gross = row[4], row[5]
    created_at, updated_at = row[10], row[11]
    if not isinstance(baseline, int) or not isinstance(gross, int):
        raise AssertionError("plan counts")
    if not isinstance(created_at, int) or not isinstance(updated_at, int):
        raise AssertionError("plan clock")
    return _Plan(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        baseline,
        gross,
        _real(row[6]),
        _optional_text(row[7]),
        _optional_text(row[8]),
        _optional_int(row[9]),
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


def _primary_key(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    ranked = sorted(
        (column.pk, column.name) for column in _columns(connection, table) if column.pk > 0
    )
    return tuple(name for _pk, name in ranked)


def _quoted_in(sql: str, column: str) -> tuple[str, ...]:
    compact = " ".join(sql.split())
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
    value = _cell(connection, "SELECT strict FROM pragma_table_list WHERE name = ?", (table,))
    if not isinstance(value, int):
        raise AssertionError(table)
    return value


def _revision(connection: sqlite3.Connection) -> str:
    rows = _rows(connection, "SELECT version_num FROM alembic_version")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], str):
        raise AssertionError("revision")
    return rows[0][0]


def _count(connection: sqlite3.Connection, sql: str) -> int:
    value = _cell(connection, sql)
    if not isinstance(value, int):
        raise AssertionError(value)
    return value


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


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int):
        raise AssertionError(value)
    return value


def _real(value: object) -> float:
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
        if len(row) != 2 or not isinstance(row[0], str) or not isinstance(row[1], str):
            raise AssertionError("schema row")
        found.append((row[0], row[1]))
    return tuple(found)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
