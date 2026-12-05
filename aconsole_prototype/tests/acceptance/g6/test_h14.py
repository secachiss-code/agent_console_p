"""H14: return an archived work session through the project FSM.

The real state database and published writer are used throughout. Two sessions
are archived: the first still has its worktree directory, the second had its
directory removed and records that removal. Restoring the first activates it,
leaves the writer lease free, and preserves the linked plan, the active node,
and the handover history. Restoring the second is a domain refusal and leaves
the stored row archived and unchanged.

A repeat restore of the now active session is idempotent: it returns the same
snapshot and issues no second UPDATE. The removed session stays archived after
the refusal and after a repeated attempt. Foreign project scope, a missing
session, and a malformed id are rejected before the stored rows change.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.restore_session import RestoreSession
from contracts.snapshot_dto import SessionSnapshot
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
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

_PROJECT = "prj_h14"
_OTHER_PROJECT = "prj_h14_other"
_RESTORABLE = "ses_h14_restorable"
_REMOVED = "ses_h14_removed"
_MISSING = "ses_h14_missing"
_PLAN = "pln_h14"
_NODE = "nod_h14_root"
_HANDOVER = "hnd_h14"
_NOW_MS = 1_700_000_000_000

_PERSISTED = " ".join(
    (
        "SELECT status, writer_tab_id, workspace_removed, active_node_id,",
        "title, worktree_path, is_isolated_worker, base_ref_oid,",
        "updated_at_epoch_ms",
        "FROM work_sessions WHERE session_id = ? AND project_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str


def _principal() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_restore_activates_present_workspace_and_refuses_removed_one(
    tmp_path: Path,
) -> None:
    asyncio.run(_restore_both(tmp_path))


async def _restore_both(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    restorable, removed = _prepare_workspaces(tmp_path)
    writer = _writer(path)
    restore = RestoreSession(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: _seed(connection, restorable, removed))
        await writer.submit(_install_restore_counter)
        restorable_before = _persisted(path, _RESTORABLE)
        removed_before = _persisted(path, _REMOVED)
        assert restorable_before[0] == SessionStatus.ARCHIVED.value
        assert restorable_before[2] == 0
        assert restorable_before[3] == _NODE
        assert removed_before[0] == SessionStatus.ARCHIVED.value
        assert removed_before[2] == 1
        assert removed_before[3] == _NODE
        assert restorable.is_dir()
        assert not removed.exists()
        assert _restore_writes(path) == 0
        plan_before = _read_plan(path)
        handovers_before = _handover_count(path)
        assert handovers_before == 1

        # 1. The archived session with a present workspace becomes active. The
        #    writer lease stays free and the previous plan link is preserved.
        activated = await restore.restore(_principal(), _RESTORABLE)
        assert isinstance(activated, SessionSnapshot)
        assert activated.session_id == _RESTORABLE
        assert activated.project_id == _PROJECT
        assert activated.title == "H14 restore"
        assert activated.status == SessionStatus.ACTIVE.value
        assert activated.writer_tab_id is None

        restorable_after = _persisted(path, _RESTORABLE)
        assert restorable_after[0] == SessionStatus.ACTIVE.value
        assert restorable_after[1] is None
        assert restorable_after[2] == 0
        assert restorable_after[3] == _NODE
        assert restorable_after[4] == restorable_before[4]
        assert restorable_after[5] == restorable_before[5]
        assert restorable_after[6] == restorable_before[6]
        assert restorable_after[7] == restorable_before[7]
        assert restorable_after[8] != restorable_before[8]
        assert _restore_writes(path) == 1

        # 2. The linked plan graph and the handover history remain readable.
        assert _read_plan(path) == plan_before
        assert _read_plan(path).nodes_by_key["ROOT"].node_id == _NODE
        assert _handover_count(path) == handovers_before

        # 3. The archived session whose worktree was removed receives the
        #    domain refusal and stays archived without any write.
        with pytest.raises(AconsoleError) as refusal:
            _ = await restore.restore(_principal(), _REMOVED)
        assert refusal.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert refusal.value.category == ErrorCategory.DOMAIN
        assert "worktree was deleted" in refusal.value.message
        assert _persisted(path, _REMOVED) == removed_before
        assert _restore_writes(path) == 1
        assert _read_plan(path) == plan_before
        assert _handover_count(path) == handovers_before

        # 4. Repeating an active restore is the same snapshot with no UPDATE,
        #    so the activation timestamp cannot move twice.
        repeated = await restore.restore(_principal(), _RESTORABLE)
        assert repeated == activated
        assert _persisted(path, _RESTORABLE) == restorable_after
        assert _restore_writes(path) == 1

        # 5. The removed session remains archived after a repeated refusal.
        with pytest.raises(AconsoleError) as repeated_refusal:
            _ = await restore.restore(_principal(), _REMOVED)
        assert repeated_refusal.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert _persisted(path, _REMOVED) == removed_before
        assert _restore_writes(path) == 1
    finally:
        await writer.aclose()

    reopened = _read(path, _RESTORABLE)
    assert reopened.status is SessionStatus.ACTIVE
    assert reopened.writer_tab_id is None
    assert reopened.workspace_removed is False
    assert reopened.base_ref_oid == "a" * 40
    assert _read(path, _REMOVED).status is SessionStatus.ARCHIVED
    assert _read(path, _REMOVED).workspace_removed is True
    assert _read_plan(path) == plan_before


@pytest.mark.thread_unsafe
def test_scope_missing_session_and_bad_id_are_checked_before_write(
    tmp_path: Path,
) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    restorable, removed = _prepare_workspaces(tmp_path)
    writer = _writer(path)
    restore = RestoreSession(SqliteSessionUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: _seed(connection, restorable, removed))
        restorable_before = _persisted(path, _RESTORABLE)
        removed_before = _persisted(path, _REMOVED)

        with pytest.raises(AconsoleError) as project:
            _ = await restore.restore(_Principal(_OTHER_PROJECT), _RESTORABLE)
        assert project.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert project.value.details["check"] == "project"
        assert _persisted(path, _RESTORABLE) == restorable_before
        assert _persisted(path, _REMOVED) == removed_before

        with pytest.raises(AconsoleError) as missing:
            _ = await restore.restore(_principal(), _MISSING)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "session_scope"
        assert _persisted(path, _RESTORABLE) == restorable_before

        with pytest.raises(AconsoleError) as empty:
            _ = await restore.restore(_principal(), "")
        assert empty.value.code == ErrorCode.INVALID_PARAMS
        assert empty.value.details["check"] == "session_id"

        with pytest.raises(AconsoleError) as poisoned:
            _ = await restore.restore(_principal(), "ses\x00h14")
        assert poisoned.value.code == ErrorCode.INVALID_PARAMS
        assert poisoned.value.details["check"] == "session_id"
        assert _persisted(path, _RESTORABLE) == restorable_before
        assert _persisted(path, _REMOVED) == removed_before
    finally:
        await writer.aclose()

    assert _read(path, _RESTORABLE).status is SessionStatus.ARCHIVED
    assert _read(path, _REMOVED).status is SessionStatus.ARCHIVED


def _prepare_workspaces(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "worktrees"
    root.mkdir()
    restorable = root / "restorable"
    restorable.mkdir()
    removed = root / "removed"
    removed.mkdir()
    removed.rmdir()
    return restorable, removed


def _seed(connection: sqlite3.Connection, restorable: Path, removed: Path) -> None:
    save_session(connection, _session(_RESTORABLE, restorable, workspace_removed=False))
    save_session(connection, _session(_REMOVED, removed, workspace_removed=True))
    save_plan(connection, _plan(), _PROJECT)
    _link_active_node(connection, _RESTORABLE, _NODE)
    _link_active_node(connection, _REMOVED, _NODE)
    _insert_handover(connection, _RESTORABLE)


def _session(session_id: str, worktree: Path, *, workspace_removed: bool) -> WorkSession:
    return WorkSession(
        session_id=session_id,
        project_id=_PROJECT,
        title="H14 restore",
        worktree_path=str(worktree),
        status=SessionStatus.ARCHIVED,
        writer_tab_id=None,
        workspace_removed=workspace_removed,
        is_isolated_worker=False,
        base_ref_oid="a" * 40,
    )


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            plan_id=_PLAN,
            title="H14 linked plan",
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
                paths=("src/h14.py",),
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
        (_HANDOVER, session_id, "agent-h14", "archive", "ready", _NOW_MS),
    ).close()


def _install_restore_counter(connection: sqlite3.Connection) -> None:
    _ = connection.execute("CREATE TABLE restore_writes (n INTEGER NOT NULL)").close()
    _ = connection.execute("INSERT INTO restore_writes (n) VALUES (0)").close()
    _ = connection.execute(
        " ".join(
            (
                "CREATE TRIGGER count_restore_write",
                "AFTER UPDATE OF status ON work_sessions",
                "WHEN NEW.status = 'active' AND OLD.status = 'archived'",
                "BEGIN UPDATE restore_writes SET n = n + 1; END",
            )
        )
    ).close()


def _restore_writes(path: Path) -> int:
    value = _one(path, "SELECT n FROM restore_writes", ())[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _handover_count(path: Path) -> int:
    value = _one(
        path,
        "SELECT COUNT(*) FROM handovers WHERE session_id = ?",
        (_RESTORABLE,),
    )[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _persisted(path: Path, session_id: str) -> tuple[object, ...]:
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


def _read(path: Path, session_id: str) -> WorkSession:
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
