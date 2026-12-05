"""H09: transfer the single worktree writer to another tab.

The real state database and published writer are used throughout. Session ``s``
starts with writer A and target tab B. A confirmed handoff stores B as the only
writer and appends one handover row in the same transaction. The PTY router then
proves the mutation boundary: A's next input is rejected as ``WORKTREE_BUSY``
while B reaches the terminal queue. A repeated handoff from A is rejected
without another row, and a handoff whose previous process stop is unconfirmed
leaves the owner untouched. A failing handover insert rolls the owner update
back, so the writer and its audit record commit together.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import TypeGuard
from uuid import UUID

import pytest

from application.use_cases.handoff_writer import HandoffWriter, WriterState
from application.use_cases.read_app_snapshot import Principal
from contracts.pty_frame import PtyFrame, PtyFrameKind, encode_pty_frame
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
from presentation.transport.pty_input_protocol import PtyOwner
from presentation.transport.pty_input_router import PtyInputRouter

_PROJECT = "prj_h09"
_OTHER_PROJECT = "prj_h09_other"
_SESSION = "ses_h09"
_MISSING = "ses_h09_missing"
_TAB_A = "tab_h09_a"
_TAB_B = "tab_h09_b"
_TAB_C = "tab_h09_c"
_WORKTREE = "/worktrees/h09"
_PTY = UUID("00112233-4455-6677-8899-aabbccddeeff")

_PERSISTED = " ".join(
    (
        "SELECT session_id, project_id, writer_tab_id, status, updated_at_epoch_ms",
        "FROM work_sessions WHERE session_id = ? AND project_id = ?",
    )
)
_HANDOVER = " ".join(
    (
        "SELECT handover_id, session_id, from_agent_id, goal, done_summary",
        "FROM handovers WHERE session_id = ?",
    )
)


class _Gate:
    """Deterministic stand-in for the live PTY and isolated-helper registry."""

    def __init__(self, stopped: bool) -> None:
        self.stopped: bool = stopped
        self.checks: int = 0

    async def confirm_stopped(self, session_id: str) -> bool:
        assert session_id
        self.checks += 1
        return self.stopped

    def stop(self) -> None:
        self.stopped = True


class _SessionTerminal:
    """A PTY whose owner is read from the persisted work session on each write."""

    def __init__(self, path: Path) -> None:
        self._path: Path = path
        self.writes: list[tuple[Principal, UUID, bytes]] = []

    def owner_of(self, pty_id: UUID) -> PtyOwner | None:
        if pty_id != _PTY:
            return None
        session = _read(self._path)
        return PtyOwner(session.project_id, session.writer_tab_id)

    def write_for_writer(
        self,
        principal: Principal,
        pty_id: UUID,
        payload: bytes,
    ) -> None:
        self.writes.append((principal, pty_id, payload))


def _principal(tab_id: str, project_id: str = _PROJECT) -> Principal:
    return Principal(project_id=project_id, tab_id=tab_id)


def _frame(payload: bytes) -> bytes:
    return encode_pty_frame(PtyFrame(PtyFrameKind.INPUT, _PTY, payload))


@pytest.mark.thread_unsafe
def test_handoff_moves_writer_and_rejects_the_previous_caller(tmp_path: Path) -> None:
    asyncio.run(_handoff_moves_writer(tmp_path))


async def _handoff_moves_writer(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    gate = _Gate(stopped=True)
    handoff = HandoffWriter(SqliteSessionUnitOfWork(_PROJECT, writer), gate)
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_TAB_A)))
        await writer.submit(_install_writer_counter)
        before = _persisted(path)
        assert before[2] == _TAB_A
        assert _handover_count(path) == 0

        # 1. The confirmed handoff commits B as the only writer and one record.
        moved = await handoff.handoff(_principal(_TAB_A), _SESSION, _TAB_B)
        assert moved == WriterState(_SESSION, _PROJECT, _TAB_B, SessionStatus.ACTIVE)
        assert moved.owner_tab_id == _TAB_B
        assert gate.checks == 1
        assert _persisted(path)[2] == _TAB_B
        assert _writer_updates(path) == 1
        assert _handover_count(path) == 1
        record = _handover_row(path)
        handover_id = record[0]
        assert isinstance(handover_id, str)
        assert handover_id.startswith("hnd_")
        assert record[1] == _SESSION
        assert record[2] == _TAB_A
        assert _TAB_B in f"{record[3]} {record[4]}"
        handed_off = _persisted(path)

        # 2. A mutation from A is refused, while B reaches the input queue.
        terminal = _SessionTerminal(path)
        router = PtyInputRouter(terminal)
        with pytest.raises(AconsoleError) as stale:
            await router.dispatch(_principal(_TAB_A), _frame(b"a"))
        assert stale.value.code == ErrorCode.WORKTREE_BUSY
        assert stale.value.details["check"] == "writer"
        assert stale.value.details["owner_tab_id"] == _TAB_B
        assert terminal.writes == []

        await router.dispatch(_principal(_TAB_B), _frame(b"b"))
        assert [write[0].tab_id for write in terminal.writes] == [_TAB_B]
        assert [write[2] for write in terminal.writes] == [b"b"]

        # 3. A cannot hand off again, and the rejected call adds no record.
        with pytest.raises(AconsoleError) as late:
            _ = await handoff.handoff(_principal(_TAB_A), _SESSION, _TAB_C)
        assert late.value.code == ErrorCode.WORKTREE_BUSY
        assert late.value.details["owner_tab_id"] == _TAB_B
        assert _persisted(path) == handed_off
        assert _handover_count(path) == 1
        assert _writer_updates(path) == 1
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id == _TAB_B


@pytest.mark.thread_unsafe
def test_unconfirmed_stop_leaves_the_owner_unchanged(tmp_path: Path) -> None:
    asyncio.run(_stop_gate_blocks_handoff(tmp_path))


async def _stop_gate_blocks_handoff(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    gate = _Gate(stopped=False)
    handoff = HandoffWriter(SqliteSessionUnitOfWork(_PROJECT, writer), gate)
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_TAB_A)))
        await writer.submit(_install_writer_counter)
        before = _persisted(path)

        with pytest.raises(AconsoleError) as running:
            _ = await handoff.handoff(_principal(_TAB_A), _SESSION, _TAB_B)
        assert running.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert running.value.details["check"] == "process_stopped"
        assert gate.checks == 1
        assert _persisted(path) == before
        assert _writer_updates(path) == 0
        assert _handover_count(path) == 0

        # The coordinated stop is the only thing that unlocks the transfer.
        gate.stop()
        moved = await handoff.handoff(_principal(_TAB_A), _SESSION, _TAB_B)
        assert moved.writer_tab_id == _TAB_B
        assert gate.checks == 2
        assert _persisted(path)[2] == _TAB_B
        assert _writer_updates(path) == 1
        assert _handover_count(path) == 1
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id == _TAB_B


@pytest.mark.thread_unsafe
def test_failed_handover_insert_rolls_the_owner_update_back(tmp_path: Path) -> None:
    asyncio.run(_handover_and_owner_commit_together(tmp_path))


async def _handover_and_owner_commit_together(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    handoff = HandoffWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_TAB_A)))
        await writer.submit(_install_writer_counter)
        await writer.submit(_install_failing_handover)
        before = _persisted(path)

        with pytest.raises(sqlite3.IntegrityError):
            _ = await handoff.handoff(_principal(_TAB_A), _SESSION, _TAB_B)
        assert _persisted(path) == before
        assert _persisted(path)[2] == _TAB_A
        assert _writer_updates(path) == 0
        assert _handover_count(path) == 0

        # Removing the storage fault lets the same transfer commit both rows.
        await writer.submit(_drop_failing_handover)
        moved = await handoff.handoff(_principal(_TAB_A), _SESSION, _TAB_B)
        assert moved.writer_tab_id == _TAB_B
        assert _persisted(path)[2] == _TAB_B
        assert _writer_updates(path) == 1
        assert _handover_count(path) == 1
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id == _TAB_B


@pytest.mark.thread_unsafe
def test_scope_ids_and_missing_session_are_checked_before_write(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    handoff = HandoffWriter(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_session(connection, _session(_TAB_A)))
        before = _persisted(path)

        with pytest.raises(AconsoleError) as project:
            _ = await handoff.handoff(_principal(_TAB_A, _OTHER_PROJECT), _SESSION, _TAB_B)
        assert project.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert project.value.details["check"] == "project"
        assert _persisted(path) == before

        with pytest.raises(AconsoleError) as missing:
            _ = await handoff.handoff(_principal(_TAB_A), _MISSING, _TAB_B)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        assert _persisted(path) == before

        for bad in ("", "tab_h09\x00b"):
            with pytest.raises(AconsoleError) as target:
                _ = await handoff.handoff(_principal(_TAB_A), _SESSION, bad)
            assert target.value.code == ErrorCode.INVALID_PARAMS
            assert target.value.details["check"] == "new_tab_id"
            assert _persisted(path) == before

        with pytest.raises(AconsoleError) as caller:
            _ = await handoff.handoff(_principal(""), _SESSION, _TAB_B)
        assert caller.value.code == ErrorCode.INVALID_PARAMS
        assert caller.value.details["check"] == "tab"
        assert _persisted(path) == before
    finally:
        await writer.aclose()

    assert _read(path).writer_tab_id == _TAB_A


def _session(owner: str | None) -> WorkSession:
    return WorkSession(
        session_id=_SESSION,
        project_id=_PROJECT,
        title="H09 handoff",
        worktree_path=_WORKTREE,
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


def _install_failing_handover(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        " ".join(
            (
                "CREATE TRIGGER fail_handover_insert",
                "BEFORE INSERT ON handovers",
                "BEGIN SELECT RAISE(ABORT, 'handover storage failed'); END",
            )
        )
    ).close()


def _drop_failing_handover(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TRIGGER fail_handover_insert").close()


def _persisted(path: Path) -> tuple[object, ...]:
    return _one(path, _PERSISTED, (_SESSION, _PROJECT))


def _handover_count(path: Path) -> int:
    value = _one(path, "SELECT COUNT(*) FROM handovers", ())[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _handover_row(path: Path) -> tuple[object, ...]:
    return _one(path, _HANDOVER, (_SESSION,))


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
