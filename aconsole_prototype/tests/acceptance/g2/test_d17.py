"""D17: restore and save WorkSession inside one project scope.

The test uses the real state revision 0001 table. An archived session with an
unset writer survives two mapper passes with its enum, nullable writer, boolean
flags, and OID intact. A foreign project cannot read the row or update it.
An unknown status is reported as an integrity error, and ``save`` leaves the
transaction boundary to its caller.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import TypeGuard

import pytest

from core.errors.aconsole_error import AconsoleError
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.session_repository import (
    SessionRepository,
    row_to_session_fields,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

_PROJECT = "prj_d17"
_OTHER_PROJECT = "prj_d17_other"
_SESSION = "ses_d17"
_ACTIVE_SESSION = "ses_d17_active"
_OID = "9f1c0b7a2d3e4f5061728394a5b6c7d8e9f00112"
_NOW_MS = 1_700_000_000_000

_INSERT = " ".join(
    (
        "INSERT INTO work_sessions (session_id, project_id, title, worktree_path,",
        "status, writer_tab_id, workspace_removed, is_isolated_worker,",
        "base_ref_oid, active_node_id, created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
    )
)
_SELECT = " ".join(
    (
        "SELECT session_id, project_id, title, worktree_path, status,",
        "writer_tab_id, workspace_removed, is_isolated_worker, base_ref_oid",
        "FROM work_sessions WHERE session_id = ? AND project_id = ?",
    )
)
_PERSISTED = " ".join(
    (
        "SELECT session_id, project_id, title, worktree_path, status,",
        "writer_tab_id, workspace_removed, is_isolated_worker, base_ref_oid,",
        "active_node_id, created_at_epoch_ms FROM work_sessions",
        "WHERE session_id = ? AND project_id = ?",
    )
)
_COUNT = "SELECT COUNT(*) FROM work_sessions WHERE session_id = ? AND project_id = ?"


def test_archived_round_trip_keeps_enum_nullable_and_flags(tmp_path: Path) -> None:
    connection = _open(tmp_path)
    try:
        _insert_archived(connection)
        repository = SessionRepository(connection)

        # 1. The stored row is archived with writer unset.
        loaded = repository.get(_PROJECT, _SESSION)
        assert loaded is not None
        assert loaded.status is SessionStatus.ARCHIVED
        assert loaded.writer_tab_id is None
        assert loaded.workspace_removed is True
        assert loaded.is_isolated_worker is True
        assert loaded.base_ref_oid == _OID
        first_fields = row_to_session_fields(_row(connection, _SELECT, (_SESSION, _PROJECT)))
        assert first_fields["status"] is SessionStatus.ARCHIVED
        assert first_fields["writer_tab_id"] is None

        # 2-3. Two load/save passes preserve every persisted aggregate field.
        before = _row(connection, _PERSISTED, (_SESSION, _PROJECT))
        repository.save(connection, loaded)
        seconds = repository.get(_PROJECT, _SESSION)
        assert seconds is not None
        assert seconds == loaded
        repository.save(connection, seconds)
        after = _row(connection, _PERSISTED, (_SESSION, _PROJECT))
        assert after == before
        assert repository.get(_PROJECT, _SESSION) == loaded

        # 4. The same id under another project sees no aggregate.
        assert repository.get(_OTHER_PROJECT, _SESSION) is None
    finally:
        connection.close()


def test_read_pool_source_reads_the_same_project_scope(tmp_path: Path) -> None:
    connection = _open(tmp_path)
    pool: SqliteReadPool | None = None
    try:
        _insert_archived(connection)
        pool = SqliteReadPool(
            tmp_path / "project" / "state.db",
            size=1,
            connect=open_project_reader,
        )
        loaded = SessionRepository(pool).get(_PROJECT, _SESSION)
        assert loaded is not None
        assert loaded.status is SessionStatus.ARCHIVED
        assert loaded.writer_tab_id is None
    finally:
        if pool is not None:
            pool.close()
        connection.close()


def test_archive_restore_round_trip_and_foreign_write_is_rejected(tmp_path: Path) -> None:
    connection = _open(tmp_path)
    try:
        repository = SessionRepository(connection)
        active = WorkSession(
            session_id=_ACTIVE_SESSION,
            project_id=_PROJECT,
            title="Active task",
            worktree_path="/worktrees/d17-active",
            writer_tab_id="tab-a",
            base_ref_oid=_OID,
        )
        repository.save(connection, active)

        current = repository.get(_PROJECT, _ACTIVE_SESSION)
        assert current is not None
        assert current.status is SessionStatus.ACTIVE
        assert current.writer_tab_id == "tab-a"

        current.archive()
        repository.save(connection, current)
        archived = repository.get(_PROJECT, _ACTIVE_SESSION)
        assert archived is not None
        assert archived.status is SessionStatus.ARCHIVED
        assert archived.writer_tab_id is None
        assert archived.workspace_removed is False

        archived.restore()
        repository.save(connection, archived)
        restored = repository.get(_PROJECT, _ACTIVE_SESSION)
        assert restored is not None
        assert restored.status is SessionStatus.ACTIVE
        assert restored.writer_tab_id is None

        restored.archive(workspace_removed=True)
        repository.save(connection, restored)
        removed = repository.get(_PROJECT, _ACTIVE_SESSION)
        assert removed is not None
        assert removed.status is SessionStatus.ARCHIVED
        assert removed.workspace_removed is True
        with pytest.raises(AconsoleError):
            removed.restore()

        # A write carrying another project id cannot update or create a row
        # for this session id.
        before = _row(connection, _PERSISTED, (_ACTIVE_SESSION, _PROJECT))
        foreign = replace(
            removed,
            project_id=_OTHER_PROJECT,
            worktree_path="/worktrees/d17-foreign",
        )
        with pytest.raises(sqlite3.IntegrityError, match="another project"):
            repository.save(connection, foreign)
        assert repository.get(_PROJECT, _ACTIVE_SESSION) == removed
        assert repository.get(_OTHER_PROJECT, _ACTIVE_SESSION) is None
        assert _row(connection, _PERSISTED, (_ACTIVE_SESSION, _PROJECT)) == before
    finally:
        connection.close()


def test_unknown_status_is_an_integrity_error(tmp_path: Path) -> None:
    connection = _open(tmp_path)
    try:
        _ignore_checks(connection, enabled=True)
        try:
            _insert_archived(connection, status="paused")
        finally:
            _ignore_checks(connection, enabled=False)

        with pytest.raises(sqlite3.IntegrityError, match="unknown value"):
            _ = SessionRepository(connection).get(_PROJECT, _SESSION)
    finally:
        connection.close()


def test_save_uses_the_callers_transaction_without_commit(tmp_path: Path) -> None:
    connection = _open(tmp_path)
    try:
        session = WorkSession(
            session_id=_ACTIVE_SESSION,
            project_id=_PROJECT,
            title="Transactional task",
            worktree_path="/worktrees/d17-transaction",
            writer_tab_id=None,
            base_ref_oid=_OID,
        )
        _ = connection.execute("BEGIN IMMEDIATE").close()
        try:
            SessionRepository(connection).save(connection, session)
            assert _count(connection, _ACTIVE_SESSION, _PROJECT) == 1
        finally:
            _ = connection.execute("ROLLBACK").close()
        assert _count(connection, _ACTIVE_SESSION, _PROJECT) == 0
    finally:
        connection.close()


def _open(tmp_path: Path) -> sqlite3.Connection:
    root = tmp_path / "project"
    root.mkdir()
    state_path = root / "state.db"
    upgrade(state_path)
    return open_project_writer(state_path)


def _insert_archived(
    connection: sqlite3.Connection,
    *,
    status: str = "archived",
) -> None:
    _ = connection.execute(
        _INSERT,
        (
            _SESSION,
            _PROJECT,
            "Archived task",
            "/worktrees/d17-archived",
            status,
            None,
            1,
            1,
            _OID,
            _NOW_MS,
            _NOW_MS,
        ),
    ).close()


def _ignore_checks(connection: sqlite3.Connection, *, enabled: bool) -> None:
    value = "ON" if enabled else "OFF"
    _ = connection.execute(f"PRAGMA ignore_check_constraints = {value}").close()


def _row(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...]:
    cursor = connection.execute(sql, parameters)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not _is_row(raw):
        raise AssertionError("expected one row")
    return raw


def _count(connection: sqlite3.Connection, session_id: str, project_id: str) -> int:
    raw = _row(connection, _COUNT, (session_id, project_id))
    value = raw[0]
    if not isinstance(value, int) or isinstance(value, bool):
        raise AssertionError("expected an integer count")
    return value


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
