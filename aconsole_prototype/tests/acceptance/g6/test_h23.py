"""H23: register one project session exactly once per external request id.

The real settings registry (D23 plus the agent profile table), the real state
database, and the published writer are used throughout. Two identical create
requests return one session id and one ``work_sessions`` row, including after
the writer is restarted. A changed title under the same request id conflicts
without adding a row. The same external request id in another project creates
that project's own session. A failed worktree preparation removes only the
partial directory and a retry reuses the reservation.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard, cast

import pytest

from application.use_cases.create_session import CreateSession
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from infrastructure.persistence.agent_profile_store import AgentProfileStore
from infrastructure.persistence.migrations.settings import upgrade as upgrade_settings
from infrastructure.persistence.migrations.state import upgrade as upgrade_state
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.settings_connection import open_settings_connection
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.worktree_preparer import DirectoryWorktreePreparer

_PROJECT_A = "prj_h23_a"
_PROJECT_B = "prj_h23_b"
_ACTOR = "actor_h23"
_PROFILE = "profile_h23"
_REQUEST = "req_h23_create"
_TITLE = "H23 session"
_KEY = "h23-settings-key"
_NOW_MS = 1_700_000_000_000

_SESSION_ROW = " ".join(
    (
        "SELECT session_id, worktree_path, title, status FROM work_sessions",
        "WHERE session_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor_id: str
    project_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Rig:
    use_case: CreateSession
    writer: SqliteWriterThread
    root: Path
    state: Path


@dataclass(slots=True)
class _World:
    settings: sqlite3.Connection
    registry: ProjectRegistryStore
    profiles: AgentProfileStore
    roots: dict[str, Path]
    writers: list[SqliteWriterThread]

    async def close(self) -> None:
        for writer in self.writers:
            await writer.aclose()
        self.settings.close()


@dataclass(frozen=True, slots=True)
class _FailingPreparer:
    async def prepare(self, path: Path) -> None:
        await DirectoryWorktreePreparer().prepare(path)
        raise RuntimeError("prepare failed")

    async def cleanup(self, path: Path) -> None:
        await DirectoryWorktreePreparer().cleanup(path)


@pytest.mark.thread_unsafe
def test_repeat_returns_one_session_and_changed_title_conflicts(tmp_path: Path) -> None:
    asyncio.run(_repeat_and_conflict(tmp_path))


async def _repeat_and_conflict(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        rig = await _rig(world, _PROJECT_A)
        first = await rig.use_case.execute(
            _principal(_PROJECT_A),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )
        second = await rig.use_case.execute(
            _principal(_PROJECT_A),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )

        assert first.session_id == second.session_id
        assert first.project_id == second.project_id == _PROJECT_A
        assert first.title == second.title == _TITLE
        assert first.status == second.status == "active"
        assert _session_count(rig.state) == 1
        assert _replay_count(rig.state) == 1

        worktree = rig.root / ".aconsole" / "worktrees" / first.session_id
        assert worktree.is_dir()
        row = _session_row(rig.state, first.session_id)
        assert row[1] == str(worktree)

        with pytest.raises(AconsoleError) as conflict:
            _ = await rig.use_case.execute(
                _principal(_PROJECT_A),
                _REQUEST,
                "changed title",
                _PROFILE,
            )
        assert conflict.value.code == ErrorCode.INVALID_PARAMS
        assert conflict.value.category == ErrorCategory.VALIDATION
        assert conflict.value.details["check"] == "request_digest"
        assert _session_count(rig.state) == 1
        assert _replay_count(rig.state) == 1
        assert _session_row(rig.state, first.session_id) == row
    finally:
        await world.close()


@pytest.mark.thread_unsafe
def test_repeat_after_restart_returns_the_same_session(tmp_path: Path) -> None:
    asyncio.run(_repeat_after_restart(tmp_path))


async def _repeat_after_restart(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        rig = await _rig(world, _PROJECT_A)
        first = await rig.use_case.execute(
            _principal(_PROJECT_A),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )
        await rig.writer.aclose()

        restarted = await _rig(world, _PROJECT_A)
        second = await restarted.use_case.execute(
            _principal(_PROJECT_A),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )

        assert second.session_id == first.session_id
        assert second.project_id == _PROJECT_A
        assert _session_count(restarted.state) == 1
        assert _replay_count(restarted.state) == 1
    finally:
        await world.close()


@pytest.mark.thread_unsafe
def test_same_request_in_another_project_has_its_own_session(tmp_path: Path) -> None:
    asyncio.run(_project_isolation(tmp_path))


async def _project_isolation(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        rig_a = await _rig(world, _PROJECT_A)
        rig_b = await _rig(world, _PROJECT_B)
        first = await rig_a.use_case.execute(
            _principal(_PROJECT_A),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )
        other = await rig_b.use_case.execute(
            _principal(_PROJECT_B),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )

        assert other.session_id != first.session_id
        assert other.project_id == _PROJECT_B
        assert _session_ids(rig_a.state) == (first.session_id,)
        assert _session_ids(rig_b.state) == (other.session_id,)
        assert _session_count(rig_a.state) == 1
        assert _session_count(rig_b.state) == 1

        with pytest.raises(AconsoleError) as foreign:
            _ = await rig_a.use_case.execute(
                _principal(_PROJECT_B),
                _REQUEST,
                _TITLE,
                _PROFILE,
            )
        assert foreign.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert _session_count(rig_a.state) == 1

        with pytest.raises(AconsoleError) as profile:
            _ = await rig_a.use_case.execute(
                _principal(_PROJECT_A),
                "req_h23_unknown_profile",
                _TITLE,
                "profile_missing",
            )
        assert profile.value.code == ErrorCode.INVALID_PARAMS
        assert profile.value.details["check"] == "profile"
        assert _replay_count(rig_a.state) == 1
    finally:
        await world.close()


@pytest.mark.thread_unsafe
def test_failed_worktree_preparation_is_cleaned_and_retried(tmp_path: Path) -> None:
    asyncio.run(_failed_preparation(tmp_path))


async def _failed_preparation(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        root = world.roots[_PROJECT_A]
        state = root / "state.db"
        upgrade_state(state)
        writer = _writer(state)
        world.writers.append(writer)
        failing = SqliteSessionCreateUnitOfWork(
            _PROJECT_A,
            writer,
            _FailingPreparer(),
        )
        use_case = CreateSession(failing, world.registry, world.profiles)

        with pytest.raises(RuntimeError, match="prepare failed"):
            _ = await use_case.execute(
                _principal(_PROJECT_A),
                _REQUEST,
                _TITLE,
                _PROFILE,
            )

        assert _session_count(state) == 0
        assert _replay_count(state) == 1
        reserved = _reserved_session_id(state)
        worktree = root / ".aconsole" / "worktrees" / reserved
        assert not worktree.exists()

        retry = CreateSession(
            SqliteSessionCreateUnitOfWork(
                _PROJECT_A,
                writer,
                DirectoryWorktreePreparer(),
            ),
            world.registry,
            world.profiles,
        )
        snapshot = await retry.execute(
            _principal(_PROJECT_A),
            _REQUEST,
            _TITLE,
            _PROFILE,
        )

        assert snapshot.session_id == reserved
        assert worktree.is_dir()
        assert _session_count(state) == 1
        assert _replay_count(state) == 1
    finally:
        await world.close()


def _world(tmp_path: Path) -> _World:
    settings_path = tmp_path / "settings.db"
    upgrade_settings(settings_path, _KEY, "0001")
    settings = open_settings_connection(settings_path, _KEY)
    roots: dict[str, Path] = {}
    for project_id in (_PROJECT_A, _PROJECT_B):
        root = tmp_path / project_id
        root.mkdir()
        roots[project_id] = root
        _insert_project(settings, project_id, root)
    _insert_profile(settings, _PROFILE)
    settings.commit()
    return _World(
        settings=settings,
        registry=ProjectRegistryStore(settings),
        profiles=AgentProfileStore(settings),
        roots=roots,
        writers=[],
    )


async def _rig(world: _World, project_id: str) -> _Rig:
    root = world.roots[project_id]
    state = root / "state.db"
    upgrade_state(state)
    writer = _writer(state)
    world.writers.append(writer)
    uow = SqliteSessionCreateUnitOfWork(
        project_id,
        writer,
        DirectoryWorktreePreparer(),
    )
    return _Rig(
        use_case=CreateSession(uow, world.registry, world.profiles),
        writer=writer,
        root=root,
        state=state,
    )


def _writer(state: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(state, connect=open_project_writer)
    writer.start()
    return writer


def _principal(project_id: str) -> _Principal:
    return _Principal(
        project_id=project_id,
        actor_id=_ACTOR,
        project_ids=frozenset({project_id}),
    )


def _insert_project(
    connection: sqlite3.Connection,
    project_id: str,
    root: Path,
) -> None:
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO projects_registry",
                "(project_id, display_name, root_path, state_db_path, is_active,",
                "last_opened_at_epoch_ms, created_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, 0, ?, ?)",
            )
        ),
        (project_id, project_id, str(root), str(root / "state.db"), _NOW_MS, _NOW_MS),
    )


def _insert_profile(connection: sqlite3.Connection, profile_id: str) -> None:
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO agent_profiles",
                "(agent_id, display_name, command_path, default_target_id,",
                "updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?)",
            )
        ),
        (profile_id, profile_id, "/usr/bin/true", "target_h23", _NOW_MS),
    )


def _session_row(state: Path, session_id: str) -> tuple[object, ...]:
    return _one(state, _SESSION_ROW, (session_id,))


def _session_ids(state: Path) -> tuple[str, ...]:
    rows = _all(state, "SELECT session_id FROM work_sessions ORDER BY session_id", ())
    values: list[str] = []
    for row in rows:
        value = row[0]
        assert isinstance(value, str)
        values.append(value)
    return tuple(values)


def _session_count(state: Path) -> int:
    return _count(state, "SELECT COUNT(*) FROM work_sessions")


def _replay_count(state: Path) -> int:
    return _count(state, "SELECT COUNT(*) FROM operation_replays")


def _reserved_session_id(state: Path) -> str:
    row = _one(state, "SELECT outcome_json FROM operation_replays", ())
    text = row[0]
    assert isinstance(text, str)
    payload = JsonSerializer.loads(text)
    assert isinstance(payload, dict)
    session_id = payload.get("session_id")
    assert isinstance(session_id, str)
    return session_id


def _count(state: Path, sql: str) -> int:
    row = _one(state, sql, ())
    value = row[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _one(
    state: Path,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...]:
    rows = _all(state, sql, parameters)
    assert len(rows) == 1
    return rows[0]


def _all(
    state: Path,
    sql: str,
    parameters: tuple[object, ...],
) -> list[tuple[object, ...]]:
    connection = open_project_reader(state)
    try:
        cursor = connection.execute(sql, parameters)
        try:
            raw: object = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_rows(raw):
        raise AssertionError("expected rows")
    return list(raw)


def _is_rows(value: object) -> TypeGuard[list[tuple[object, ...]]]:
    if not isinstance(value, list):
        return False
    rows = cast("list[object]", value)
    return all(isinstance(row, tuple) for row in rows)
