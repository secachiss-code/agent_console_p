"""H13: archive a stopped work session.

The real state database and published writer are used throughout. An active
session owns its worktree, has a handover history row, and points at a linked
frozen plan. Archiving records the confirmed workspace removal, clears the
writer, and leaves the plan graph and handover readable. A repeat archive does
not issue a second transition, so the removal record cannot be applied twice.

An active isolated helper is refused until a coordinated stop is confirmed.
Project scope, a missing session, and a non-boolean removal flag are rejected
before the stored row changes.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.archive_session import ArchiveSession
from contracts.snapshot_dto import SessionSnapshot
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import PlanRepository, save_plan
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.session_repository import SessionRepository, save_session
from infrastructure.persistence.session_uow import SqliteSessionUnitOfWork
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h13"
_OTHER_PROJECT = "prj_h13_other"
_SESSION = "ses_h13"
_HELPER = "ses_h13_helper"
_MISSING = "ses_h13_missing"
_PLAN = "pln_h13"
_NODE = "nod_h13_root"
_HANDOVER = "hnd_h13"
_OWNER = "tab_h13_a"
_WORKTREE = "/worktrees/h13"
_NOW_MS = 1_700_000_000_000

_PERSISTED = " ".join(
    (
        "SELECT session_id, project_id, writer_tab_id, status, workspace_removed,",
        "active_node_id, updated_at_epoch_ms",
        "FROM work_sessions WHERE session_id = ? AND project_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str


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


def _principal() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_archive_preserves_plan_and_repeat_does_not_transition_again(
    tmp_path: Path,
) -> None:
    asyncio.run(_archive_and_repeat(tmp_path))


async def _archive_and_repeat(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    gate = _Gate(stopped=True)
    archive = ArchiveSession(SqliteSessionUnitOfWork(_PROJECT, writer), gate)
    try:
        await writer.submit(lambda connection: _seed(connection))
        await writer.submit(_install_archive_counter)
        before = _persisted(path)
        assert before[2] == _OWNER
        assert before[3] == SessionStatus.ACTIVE.value
        assert _archive_writes(path) == 0
        plan_before = _read_plan(path)

        # 1. The confirmed workspace removal and stopped process commit one
        #    archived transition and clear the writer owner.
        archived = await archive.archive(_principal(), _SESSION, True)
        assert isinstance(archived, SessionSnapshot)
        assert archived.session_id == _SESSION
        assert archived.project_id == _PROJECT
        assert archived.title == "H13 archive"
        assert archived.status == SessionStatus.ARCHIVED.value
        assert archived.writer_tab_id is None
        assert gate.checks == 1

        stored = _persisted(path)
        assert stored[2] is None
        assert stored[3] == SessionStatus.ARCHIVED.value
        assert stored[4] == 1
        assert stored[5] == _NODE
        assert _archive_writes(path) == 1
        archived_at = stored[6]

        # 2. The linked plan graph and the handover history remain readable.
        plan_after = _read_plan(path)
        assert plan_after == plan_before
        assert plan_after.topology.phase is TopologyPhase.FROZEN
        assert plan_after.nodes_by_key["ROOT"].node_id == _NODE
        assert _handover_count(path) == 1

        # 3. A repeat archive is the same snapshot and issues no UPDATE. The
        #    confirmed removal record therefore cannot run a second time.
        repeated = await archive.archive(_principal(), _SESSION, True)
        assert repeated == archived
        assert _persisted(path) == stored
        assert _persisted(path)[6] == archived_at
        assert _archive_writes(path) == 1
        assert _handover_count(path) == 1
        assert _read_plan(path) == plan_after

        # 4. A late conflicting flag is not a new transition either.
        late = await archive.archive(_principal(), _SESSION, False)
        assert late == archived
        assert _persisted(path) == stored
        assert _archive_writes(path) == 1
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.status is SessionStatus.ARCHIVED
    assert reopened.writer_tab_id is None
    assert reopened.workspace_removed is True
    assert _read_plan(path) == plan_before


@pytest.mark.thread_unsafe
def test_active_helper_requires_a_coordinated_stop(tmp_path: Path) -> None:
    asyncio.run(_helper_must_stop(tmp_path))


async def _helper_must_stop(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    gate = _Gate(stopped=False)
    archive = ArchiveSession(SqliteSessionUnitOfWork(_PROJECT, writer), gate)
    try:
        await writer.submit(lambda connection: _seed_helper(connection))
        await writer.submit(_install_archive_counter)
        before = _persisted_for(path, _HELPER)

        with pytest.raises(AconsoleError) as running:
            _ = await archive.archive(_principal(), _HELPER, False)
        assert running.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert running.value.details["check"] == "process_stopped"
        assert _persisted_for(path, _HELPER) == before
        assert _archive_writes(path) == 0

        # A coordinated stop is the only thing that unlocks the archive.
        gate.stop()
        archived = await archive.archive(_principal(), _HELPER, False)
        assert archived.status == SessionStatus.ARCHIVED.value
        assert archived.writer_tab_id is None
        assert gate.checks == 2
        assert _archive_writes(path) == 1
    finally:
        await writer.aclose()

    assert _read(path, _HELPER).status is SessionStatus.ARCHIVED


@pytest.mark.thread_unsafe
def test_scope_missing_session_and_flag_are_checked_before_write(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    archive = ArchiveSession(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: _seed(connection))
        before = _persisted(path)

        with pytest.raises(AconsoleError) as project:
            _ = await archive.archive(_Principal(_OTHER_PROJECT), _SESSION, False)
        assert project.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert project.value.details["check"] == "project"
        assert _persisted(path) == before

        with pytest.raises(AconsoleError) as missing:
            _ = await archive.archive(_principal(), _MISSING, False)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        assert _persisted(path) == before

        bad_flag: object = 1
        with pytest.raises(AconsoleError) as flag:
            _ = await archive.archive(
                _principal(),
                _SESSION,
                bad_flag,  # pyright: ignore[reportArgumentType]
            )
        assert flag.value.code == ErrorCode.INVALID_PARAMS
        assert flag.value.details["check"] == "workspace_removed"
        assert _persisted(path) == before
    finally:
        await writer.aclose()

    assert _read(path).status is SessionStatus.ACTIVE


def _seed(connection: sqlite3.Connection) -> None:
    save_session(connection, _session(_SESSION, owner=_OWNER))
    save_plan(connection, _plan(), _PROJECT)
    _link_active_node(connection, _SESSION, _NODE)
    _insert_handover(connection, _SESSION)


def _seed_helper(connection: sqlite3.Connection) -> None:
    save_session(connection, _session(_HELPER, owner=_OWNER, isolated=True))


def _session(
    session_id: str,
    *,
    owner: str | None,
    isolated: bool = False,
) -> WorkSession:
    return WorkSession(
        session_id=session_id,
        project_id=_PROJECT,
        title="H13 archive",
        worktree_path=f"{_WORKTREE}/{session_id}",
        writer_tab_id=owner,
        is_isolated_worker=isolated,
    )


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            plan_id=_PLAN,
            title="H13 linked plan",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=1,
            contract_sha256="a" * 64,
            gates_sha256="b" * 64,
        ),
        nodes=(
            PlanNode(
                node_id=_NODE,
                plan_id=_PLAN,
                node_key="ROOT",
                level=1,
                paths=("src/h13.py",),
                title="ROOT",
            ),
        ),
        edges=(),
        project_id=_PROJECT,
        frozen_at_epoch_ms=_NOW_MS,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _link_active_node(connection: sqlite3.Connection, session_id: str, node_id: str) -> None:
    _ = connection.execute(
        " ".join(
            (
                "UPDATE work_sessions SET active_node_id = ?",
                "WHERE session_id = ? AND project_id = ?",
            )
        ),
        (node_id, session_id, _PROJECT),
    ).close()


def _insert_handover(connection: sqlite3.Connection, session_id: str) -> None:
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO handovers (handover_id, session_id, from_agent_id,",
                "goal, done_summary, decisions_json, open_questions_json,",
                "next_steps_json, diff_stat, created_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, '[]', '[]', '[]', '', ?)",
            )
        ),
        (_HANDOVER, session_id, "agent-h13", "archive", "ready", _NOW_MS),
    ).close()


def _install_archive_counter(connection: sqlite3.Connection) -> None:
    _ = connection.execute("CREATE TABLE archive_writes (n INTEGER NOT NULL)").close()
    _ = connection.execute("INSERT INTO archive_writes (n) VALUES (0)").close()
    _ = connection.execute(
        " ".join(
            (
                "CREATE TRIGGER count_archive_write",
                "AFTER UPDATE OF status ON work_sessions",
                "WHEN NEW.status = 'archived' AND OLD.status = 'active'",
                "BEGIN UPDATE archive_writes SET n = n + 1; END",
            )
        )
    ).close()


def _archive_writes(path: Path) -> int:
    value = _one(path, "SELECT n FROM archive_writes", ())[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _handover_count(path: Path) -> int:
    value = _one(
        path,
        "SELECT COUNT(*) FROM handovers WHERE session_id = ?",
        (_SESSION,),
    )[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _persisted(path: Path) -> tuple[object, ...]:
    return _persisted_for(path, _SESSION)


def _persisted_for(path: Path, session_id: str) -> tuple[object, ...]:
    return _one(path, _PERSISTED, (session_id, _PROJECT))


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


def _read(path: Path, session_id: str = _SESSION) -> WorkSession:
    connection = open_project_reader(path)
    try:
        session = SessionRepository(connection).get(_PROJECT, session_id)
    finally:
        connection.close()
    assert session is not None
    return session


def _read_plan(path: Path) -> PlanAggregate:
    connection = open_project_reader(path)
    try:
        plan = PlanRepository(connection).get(_PROJECT, _PLAN)
    finally:
        connection.close()
    assert plan is not None
    return plan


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
