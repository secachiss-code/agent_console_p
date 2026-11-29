"""H11: acquire the single writer of an existing work session.

The real state database and published writer are used throughout. Owner A keeps
the worktree after B is rejected and the ``WORKTREE_BUSY`` error names A. Two
concurrent acquires of a free worktree produce exactly one owner. A repeated
acquire by the current owner is a no-op: no update statement runs and the
stored timestamps stay unchanged.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.acquire_writer import AcquireWriter, WriterState
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.session_repository import SessionRepository, save_session
from infrastructure.persistence.session_uow import SqliteSessionUnitOfWork
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h11"
_OTHER_PROJECT = "prj_h11_other"
_SESSION = "ses_h11"
_OWNER = "tab_h11_a"
_CONTENDER = "tab_h11_b"

_PERSISTED = " ".join(
    (
        "SELECT session_id, project_id, writer_tab_id, status, updated_at_epoch_ms",
        "FROM work_sessions WHERE session_id = ? AND project_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str


def _owner() -> _Principal:
    return _Principal(_PROJECT, _OWNER)


def _contender() -> _Principal:
    return _Principal(_PROJECT, _CONTENDER)


@pytest.mark.thread_unsafe
def test_busy_keeps_owner_and_principal_checks_are_enforced(tmp_path: Path) -> None:
    asyncio.run(_busy_keeps_owner(tmp_path))


async def _busy_keeps_owner(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    acquire = AcquireWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_OWNER)))
        before = _persisted(path)

        # 1. B cannot take a worktree owned by A; the error names the owner.
        with pytest.raises(AconsoleError) as caught:
            _ = await acquire.execute(_contender(), _SESSION, _CONTENDER)
        assert caught.value.code == ErrorCode.WORKTREE_BUSY
        assert caught.value.details["owner_tab_id"] == _OWNER
        assert _OWNER in caught.value.message
        assert _persisted(path) == before

        # 2. The current owner repeats without moving the stored row.
        repeated = await acquire.execute(_owner(), _SESSION, _OWNER)
        assert repeated.writer_tab_id == _OWNER
        assert repeated.owner_tab_id == _OWNER
        assert repeated.status is SessionStatus.ACTIVE
        assert _persisted(path) == before

        # 3. A tab in the payload must be the authenticated tab.
        with pytest.raises(AconsoleError) as tab:
            _ = await acquire.execute(_contender(), _SESSION, _OWNER)
        assert tab.value.code == ErrorCode.INGEST_TAB_MISMATCH
        assert _persisted(path) == before

        # 4. A principal from another project cannot reach the session.
        with pytest.raises(AconsoleError) as project:
            _ = await acquire.execute(
                _Principal(_OTHER_PROJECT, _OWNER),
                _SESSION,
                _OWNER,
            )
        assert project.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert _persisted(path) == before

        # 5. A missing session is a validation error, not a new row.
        with pytest.raises(AconsoleError) as missing:
            _ = await acquire.execute(_owner(), "ses_h11_missing", _OWNER)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id == _OWNER


@pytest.mark.thread_unsafe
def test_race_for_a_free_worktree_yields_one_owner(tmp_path: Path) -> None:
    asyncio.run(_race_for_free_worktree(tmp_path))


async def _race_for_free_worktree(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    acquire = AcquireWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(None)))

        outcomes = await asyncio.gather(
            acquire.execute(_owner(), _SESSION, _OWNER),
            acquire.execute(_contender(), _SESSION, _CONTENDER),
            return_exceptions=True,
        )

        states = [item for item in outcomes if isinstance(item, WriterState)]
        rejected = [item for item in outcomes if isinstance(item, AconsoleError)]
        assert len(states) == 1
        assert len(rejected) == 1

        winner = states[0]
        loser = rejected[0]
        assert loser.code == ErrorCode.WORKTREE_BUSY
        assert loser.details["owner_tab_id"] == winner.writer_tab_id
        assert winner.writer_tab_id in (_OWNER, _CONTENDER)
        assert _persisted(path)[2] == winner.writer_tab_id
        assert _session_count(path) == 1
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id in (_OWNER, _CONTENDER)


@pytest.mark.thread_unsafe
def test_repeat_owner_does_not_issue_another_update(tmp_path: Path) -> None:
    asyncio.run(_repeat_owner_is_a_noop(tmp_path))


async def _repeat_owner_is_a_noop(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    acquire = AcquireWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(None)))
        await writer.submit(_install_writer_counter)

        first = await acquire.execute(_owner(), _SESSION, _OWNER)
        assert first.writer_tab_id == _OWNER
        assert _writer_updates(path) == 1

        second = await acquire.execute(_owner(), _SESSION, _OWNER)
        assert second.writer_tab_id == _OWNER
        assert _writer_updates(path) == 1
        assert _persisted(path)[2] == _OWNER
    finally:
        await writer.aclose()


def _session(owner: str | None) -> WorkSession:
    return WorkSession(
        session_id=_SESSION,
        project_id=_PROJECT,
        title="H11 writer",
        worktree_path="/worktrees/h11",
        writer_tab_id=owner,
    )


def _install_writer_counter(connection: sqlite3.Connection) -> None:
    _ = connection.execute("CREATE TABLE writer_writes (n INTEGER NOT NULL)").close()
    _ = connection.execute("INSERT INTO writer_writes (n) VALUES (0)").close()
    _ = connection.execute(
        " ".join(
            (
                "CREATE TRIGGER count_writer_write",
                "AFTER UPDATE OF writer_tab_id ON work_sessions",
                "BEGIN UPDATE writer_writes SET n = n + 1; END",
            )
        )
    ).close()


def _persisted(path: Path) -> tuple[object, ...]:
    return _one(path, _PERSISTED, (_SESSION, _PROJECT))


def _writer_updates(path: Path) -> int:
    value = _one(path, "SELECT n FROM writer_writes", ())[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _session_count(path: Path) -> int:
    value = _one(path, "SELECT COUNT(*) FROM work_sessions", ())[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _one(path: Path, sql: str, parameters: tuple[object, ...]) -> tuple[object, ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(sql, parameters)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw):
        raise AssertionError("expected one row")
    return raw


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _read(path: Path) -> WorkSession:
    connection = open_project_reader(path)
    try:
        session = SessionRepository(connection).get(_PROJECT, _SESSION)
    finally:
        connection.close()
    assert session is not None
    return session


def _open_state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _writer(path: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()
    return writer
