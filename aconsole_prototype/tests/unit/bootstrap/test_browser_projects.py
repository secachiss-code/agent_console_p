"""Several open projects of one daemon against real databases."""

from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
import threading
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_project_rpc import ProjectRpc
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.project_entry_dto import ProjectEntry, ProjectHooks, ProjectPhase
from bootstrap.settings_lease import SettingsLease
from contracts.browser_command_dto import ProjectRefParams, SessionRefParams
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.persistence.browser_setup_store import (
    list_projects,
    save_selection,
    selected_root,
)
from infrastructure.persistence.local_workspace import list_sessions, project_id_for
from infrastructure.persistence.project_db_registry import ProjectDbRegistry
from infrastructure.persistence.project_state_location import project_state_path, state_dir_for
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.worktree_preparer import DirectoryWorktreePreparer
from presentation.transport.ws_gateway import WsGateway

pytestmark = pytest.mark.thread_unsafe
_LOCAL = Principal("local")


@dataclass
class _Desk:
    root: Path
    config: AppConfig
    settings: SettingsLease
    access: BrowserAccess
    now: float = 1000.0
    agents: set[str] = field(default_factory=set)
    stopped: list[str] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)
    hold: Callable[[], Awaitable[None]] | None = None

    projects: BrowserProjects = field(init=False)
    rpc: ProjectRpc = field(init=False)

    def __post_init__(self) -> None:
        self.projects = BrowserProjects(
            self.config, self.settings, self.access,
            lambda project, root, epoch: BrowserWorkspace(
                project, root, self.config, self.settings, WsGateway(), epoch=epoch),
            ProjectHooks(self.stop, lambda project: project in self.agents, self.revoked.append),
            lambda: self.now)
        self.rpc = ProjectRpc(self.projects, self.settings, self.access)

    async def stop(self, project_id: str) -> None:
        if self.hold is not None:
            await self.hold()
        self.agents.discard(project_id)
        self.stopped.append(project_id)

    async def open(self, name: str) -> ProjectEntry:
        (self.root / name).mkdir(exist_ok=True)
        return await self.projects.open(self.root / name)

    def state(self, name: str) -> object:
        return next(row["state"] for row in self.rpc.list(_LOCAL, None)
                    if row["root"] == str(self.root / name))

    async def close(self) -> None:
        await self.projects.close_before(asyncio.get_running_loop().time() + 10)


def _roots(desk: _Desk) -> list[Path]:
    return [Path(root) for _, _, root, _ in list_projects(desk.settings.connection)]


def _password(service: str, name: str) -> str:
    return f"unit-key:{service}:{name}"


def _who(entry: ProjectEntry) -> Principal:
    return Principal(entry.project_id, "local", epoch=entry.epoch)


@contextmanager
def _desk(tmp_path: Path, limit: int | None = 8) -> Generator[_Desk]:
    config = AppConfig(settings_path=tmp_path / "data" / "settings.db", read_password=_password,
                       max_open_projects=limit)
    assert config.settings_path is not None
    config.settings_path.parent.mkdir()
    settings = SettingsLease.open(config.settings_path, config.read_password)
    try:
        yield _Desk(tmp_path, config, settings, BrowserAccess("local"))
    finally:
        settings.close()


def _run(desk: _Desk, scenario: Callable[[], Awaitable[None]]) -> None:
    async def whole() -> None:
        try:
            await scenario()
        finally:
            await desk.close()

    asyncio.run(whole())


def _write(entry: ProjectEntry, entered: threading.Event, go: threading.Event,
) -> asyncio.Future[None]:
    """Accept a write that keeps the writer thread busy until ``go``."""
    def slow_write(connection: sqlite3.Connection) -> None:
        entered.set()
        assert go.wait(20)
        _ = connection.execute("CREATE TABLE accepted_write (value INTEGER)")

    resources = entry.workspace.projects.get(entry.project_id)
    assert resources is not None
    return asyncio.ensure_future(resources.writer.submit(slow_write))


def test_failed_open_leaves_the_other_project_alone(tmp_path: Path) -> None:
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            first = await desk.open("first")
            desk.agents.add(first.project_id)
            second = tmp_path / "second"
            second.mkdir()
            state_dir = state_dir_for(desk.config.settings_path)
            assert state_dir is not None
            broken = project_state_path(
                state_dir, project_id_for(desk.settings.connection, second))
            broken.parent.mkdir(parents=True)
            _ = broken.write_bytes(b"this is not a database" * 400)

            results = await asyncio.gather(
                desk.open("second"), desk.open("second"), return_exceptions=True)
            assert all(isinstance(result, AconsoleError) for result in results)
            assert list(desk.projects.entries.values()) == [first]
            assert first.phase is ProjectPhase.OPEN and first.project_id in desk.agents
            assert desk.access.project_id == first.project_id
            assert selected_root(desk.settings.connection) == first.root
            assert _roots(desk) == [first.root]

        _run(desk, scenario)


def test_parallel_settings_write_does_not_keep_a_failed_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            first = await desk.open("first")
            opening, go = asyncio.Event(), asyncio.Event()

            async def fail(_registry: ProjectDbRegistry, _project_id: str) -> None:
                opening.set()
                _ = await go.wait()
                raise OSError("the disk is gone")

            monkeypatch.setattr(ProjectDbRegistry, "open", fail)
            second = asyncio.create_task(desk.open("second"))
            _ = await opening.wait()
            with desk.settings.connection as settings:
                save_selection(settings, first.root)
            go.set()
            with pytest.raises(AconsoleError, match="the disk is gone"):
                _ = await second
            assert _roots(desk) == [first.root]
            assert selected_root(desk.settings.connection) == first.root

        _run(desk, scenario)


def test_one_folder_opens_once_and_outlives_a_lost_request(tmp_path: Path) -> None:
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            lost = asyncio.create_task(desk.open("first"))
            await asyncio.sleep(0)
            one, two, other = await asyncio.gather(
                desk.open("first"), desk.open("first"), desk.open("second"))
            _ = lost.cancel()
            assert one is two and other is not one
            assert one.phase is other.phase is ProjectPhase.OPEN
            assert one.workspace.writer() is not other.workspace.writer()
            assert desk.stopped == []
            again = await desk.open("first")
            assert again is one and desk.access.project_id == one.project_id

        _run(desk, scenario)


def test_database_stays_taken_until_the_old_writer_ends(tmp_path: Path) -> None:
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            first = await desk.open("first")
            entered, go = threading.Event(), threading.Event()
            write = _write(first, entered, go)
            assert await asyncio.to_thread(entered.wait, 5)
            closing = desk.projects.begin_close(first)
            waiter = asyncio.create_task(asyncio.wait({closing}))
            await asyncio.sleep(0.2)
            _ = waiter.cancel()
            assert desk.projects.begin_close(first) is closing
            assert desk.state("first") == "closing" and desk.revoked == [first.project_id]
            with pytest.raises(AconsoleError) as refused:
                _ = await desk.open("first")
            assert refused.value.code is ErrorCode.SERVER_BUSY and refused.value.retryable
            with pytest.raises(AconsoleError):
                _ = desk.projects.entry(_who(first))
            go.set()
            await closing
            await write
            assert desk.state("first") == "closed"

            fresh = await desk.open("first")
            assert fresh.epoch != first.epoch
            resources = fresh.workspace.projects.get(fresh.project_id)
            assert resources is not None
            with resources.reads.connection() as connection:
                assert connection.execute("SELECT count(*) FROM accepted_write").fetchone() == (0,)
            with pytest.raises(AconsoleError, match="closed"):
                _ = desk.projects.entry(_who(first))
            with pytest.raises(AconsoleError, match="opened again"):
                _ = await desk.rpc.close(_LOCAL, ProjectRefParams(
                    project_id=first.project_id, epoch=first.epoch))
            assert fresh.phase is ProjectPhase.OPEN

        _run(desk, scenario)


def test_shutdown_names_the_projects_that_did_not_close(tmp_path: Path) -> None:
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            stuck, free = await asyncio.gather(desk.open("stuck"), desk.open("free"))
            entered, go = threading.Event(), threading.Event()
            write = _write(stuck, entered, go)
            assert await asyncio.to_thread(entered.wait, 5)
            loop = asyncio.get_running_loop()
            started = loop.time()
            with pytest.raises(TimeoutError) as late:
                await desk.projects.close_before(started + 1.0)
            assert loop.time() - started < 1.0
            assert stuck.project_id in str(late.value) and "slow_write" in str(late.value)
            assert free.project_id not in str(late.value)
            go.set()
            await write

        _run(desk, scenario)


def test_expired_deadline_still_starts_closing_and_keeps_a_busy_writer(tmp_path: Path) -> None:
    """A1.3: the stop is late, yet every project begins closing; the busy one drains."""
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            busy, idle = await asyncio.gather(desk.open("busy"), desk.open("idle"))
            entered, go = threading.Event(), threading.Event()
            write = _write(busy, entered, go)
            assert await asyncio.to_thread(entered.wait, 5)
            loop = asyncio.get_running_loop()
            with pytest.raises(TimeoutError, match=busy.project_id):
                await desk.projects.close_before(loop.time() - 1.0)
            assert busy.closing is not None and idle.closing is not None
            assert busy.phase is ProjectPhase.CLOSING
            with pytest.raises(AconsoleError) as refused:
                _ = await desk.open("busy")
            assert refused.value.code is ErrorCode.SERVER_BUSY
            await asyncio.wait_for(idle.closing, 5)
            assert busy.project_id in desk.projects.entries
            go.set()
            await write
            await asyncio.wait_for(busy.closing, 10)
            assert desk.projects.entries == {}

        _run(desk, scenario)


def test_limit_counts_closing_projects(tmp_path: Path) -> None:
    with _desk(tmp_path, limit=2) as desk:
        async def scenario() -> None:
            first, _ = await asyncio.gather(desk.open("first"), desk.open("second"))
            gate = asyncio.Event()

            async def hold() -> None:
                _ = await gate.wait()

            desk.hold = hold
            closing = desk.projects.begin_close(first)
            with pytest.raises(AconsoleError) as refused:
                _ = await desk.open("third")
            assert refused.value.details["reason"] == "limit"
            assert refused.value.details["limit"] == 2
            _ = await desk.open("second")  # An open project needs no new slot.
            gate.set()
            await closing
            assert (await desk.open("third")).phase is ProjectPhase.OPEN

        _run(desk, scenario)


def test_unused_project_is_warned_about_and_closed(tmp_path: Path) -> None:
    with _desk(tmp_path) as desk:
        async def scenario() -> None:
            entry = await desk.open("first")
            tick, guard = desk.projects.idle.tick, desk.projects.guard
            desk.now += 899
            with guard(_who(entry), "analysis.status"):
                pass
            tick()
            assert entry.phase is ProjectPhase.OPEN
            desk.now += 1
            tick()
            assert entry.phase is ProjectPhase.WARNING and entry.closes_at_ms is not None

            _ = desk.rpc.keep_open(_LOCAL, ProjectRefParams(
                project_id=entry.project_id, epoch=entry.epoch))
            desk.now += 899
            tick()
            assert entry.phase is ProjectPhase.OPEN and entry.closes_at_ms is None
            desk.now += 1
            tick()
            desk.agents.add(entry.project_id)
            desk.now += 60
            tick()
            assert entry.phase is ProjectPhase.OPEN, "new work cancels the warning"
            desk.now += 5000
            tick()
            assert entry.phase is ProjectPhase.OPEN, "an agent works without an open page"

            desk.agents.clear()
            tick()
            desk.now += 59.9
            tick()
            assert entry.phase is ProjectPhase.WARNING
            desk.now += 0.1
            with guard(_who(entry), "pty.create"):
                tick()
                assert entry.phase is ProjectPhase.OPEN, "the accepted command wins"
            desk.now += 900
            tick()
            desk.now += 60
            tick()
            assert entry.phase is ProjectPhase.CLOSING
            with pytest.raises(AconsoleError), guard(_who(entry), "pty.create"):
                raise AssertionError("admitted after the decision to close")
            assert entry.closing is not None
            await entry.closing
            assert desk.access.project_id == "local" and desk.access.project_root is None
            assert (await desk.open("first")).phase is ProjectPhase.OPEN

        _run(desk, scenario)


def test_session_folder_that_cannot_be_removed_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(path: Path) -> None:
        raise PermissionError(f"refused {path}")

    async def scenario(desk: _Desk) -> None:
        entry = await desk.open("first")
        workspace, principal = entry.workspace, _who(entry)
        resources = await workspace.projects.activate(workspace.project_id, principal)
        sessions = SqliteSessionCreateUnitOfWork(
            workspace.project_id, resources.writer, DirectoryWorktreePreparer())
        session_id = (await sessions.insert_session_once(
            workspace.project_id, "request-1", "Title", "agent", str(tmp_path / "first"), "local",
        )).session_id
        with caplog.at_level(logging.WARNING):
            result = await workspace.sessions.delete(
                principal, SessionRefParams(session_id=session_id))
        assert result["deleted"] is True
        assert list_sessions(resources.reads, workspace.project_id) == ()
        assert session_id in caplog.text
        assert "not fully removed" in caplog.text
        await desk.close()

    with _desk(tmp_path) as desk:
        monkeypatch.setattr(shutil, "rmtree", refuse)
        asyncio.run(scenario(desk))
