"""H12: release the single writer of an existing work session by its own name.

The real state database and published writer are used throughout. Owner A keeps
the worktree when B releases, and only A's call clears the stored writer. A late
release from A after a handoff A to B leaves B in place. Repeating A's release
while C owns the worktree does not revoke C. Tab, project, and missing-session
checks reject before any stored row changes.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.release_writer import ReleaseWriter, WriterState
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.session_repository import (
    SessionRepository,
    load_session,
    save_session,
)
from infrastructure.persistence.session_uow import SqliteSessionUnitOfWork
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h12"
_OTHER_PROJECT = "prj_h12_other"
_SESSION = "ses_h12"
_OWNER = "tab_h12_a"
_HANDOFF = "tab_h12_b"
_LATER = "tab_h12_c"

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


def _handoff_principal() -> _Principal:
    return _Principal(_PROJECT, _HANDOFF)


@pytest.mark.thread_unsafe
def test_only_the_current_owner_releases_and_checks_are_enforced(
    tmp_path: Path,
) -> None:
    asyncio.run(_owner_scoped_release(tmp_path))


async def _owner_scoped_release(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    release = ReleaseWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_OWNER)))
        await writer.submit(_install_writer_counter)
        before = _persisted(path)

        # 1. B does not own the worktree, so its release is a no-op.
        foreign = await release.execute(_handoff_principal(), _SESSION, _HANDOFF)
        assert isinstance(foreign, WriterState)
        assert foreign.writer_tab_id == _OWNER
        assert foreign.owner_tab_id == _OWNER
        assert foreign.status is SessionStatus.ACTIVE
        assert _persisted(path) == before
        assert _writer_updates(path) == 0

        # 2. The payload tab must be the authenticated tab.
        with pytest.raises(AconsoleError) as tab:
            _ = await release.execute(_handoff_principal(), _SESSION, _OWNER)
        assert tab.value.code == ErrorCode.INGEST_TAB_MISMATCH
        assert _persisted(path) == before

        # 3. A principal from another project cannot reach the session.
        with pytest.raises(AconsoleError) as project:
            _ = await release.execute(
                _Principal(_OTHER_PROJECT, _OWNER),
                _SESSION,
                _OWNER,
            )
        assert project.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert _persisted(path) == before

        # 4. The owner releases through exactly one guarded update.
        released = await release.execute(_owner(), _SESSION, _OWNER)
        assert released.writer_tab_id is None
        assert released.owner_tab_id is None
        assert released.status is SessionStatus.ACTIVE
        assert _persisted(path)[2] is None
        assert _writer_updates(path) == 1
        after_release = _persisted(path)

        # 5. Repeating the release is a no-op, even from another tab.
        repeated = await release.execute(_owner(), _SESSION, _OWNER)
        assert repeated.writer_tab_id is None
        assert _persisted(path) == after_release
        assert _writer_updates(path) == 1
        idle = await release.execute(_handoff_principal(), _SESSION, _HANDOFF)
        assert idle.writer_tab_id is None
        assert _persisted(path) == after_release
        assert _writer_updates(path) == 1

        # 6. A missing session is a validation error, not a new row.
        with pytest.raises(AconsoleError) as missing:
            _ = await release.execute(_owner(), "ses_h12_missing", _OWNER)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id is None


@pytest.mark.thread_unsafe
def test_late_release_after_handoff_preserves_the_new_owner(tmp_path: Path) -> None:
    asyncio.run(_late_release_preserves_owner(tmp_path))


async def _late_release_preserves_owner(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    release = ReleaseWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_OWNER)))
        await writer.submit(_install_writer_counter)

        # A hands off to B before its delayed release arrives.
        await writer.submit(lambda connection: _handoff(connection, _HANDOFF))
        assert _read(path).writer_tab_id == _HANDOFF
        handed_off = _persisted(path)
        assert _writer_updates(path) == 1

        late = await release.execute(_owner(), _SESSION, _OWNER)
        assert late.writer_tab_id == _HANDOFF
        assert _persisted(path) == handed_off
        assert _writer_updates(path) == 1

        # B can release what it now owns.
        released = await release.execute(_handoff_principal(), _SESSION, _HANDOFF)
        assert released.writer_tab_id is None
        assert _persisted(path)[2] is None
        assert _writer_updates(path) == 2

        # A handoff to C is not revoked by A's repeated release.
        await writer.submit(lambda connection: _handoff(connection, _LATER))
        assert _read(path).writer_tab_id == _LATER
        owned_by_c = _persisted(path)
        late_again = await release.execute(_owner(), _SESSION, _OWNER)
        assert late_again.writer_tab_id == _LATER
        assert _persisted(path) == owned_by_c
        assert _writer_updates(path) == 3
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id == _LATER


def _session(owner: str | None) -> WorkSession:
    return WorkSession(
        session_id=_SESSION,
        project_id=_PROJECT,
        title="H12 writer",
        worktree_path="/worktrees/h12",
        writer_tab_id=owner,
    )


def _handoff(connection: sqlite3.Connection, new_tab_id: str) -> None:
    session = load_session(connection, _PROJECT, _SESSION)
    assert session is not None
    _ = session.handoff_writer(new_tab_id)
    save_session(connection, session)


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
