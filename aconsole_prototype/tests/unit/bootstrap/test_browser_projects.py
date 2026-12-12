"""Switching projects and deleting sessions against real databases."""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.settings_lease import SettingsLease
from contracts.browser_command_dto import OpenWorkspaceParams, SessionRefParams
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.browser_setup_store import selected_root
from infrastructure.persistence.local_workspace import list_sessions, register_root
from infrastructure.persistence.project_state_location import project_state_path, state_dir_for
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.worktree_preparer import DirectoryWorktreePreparer
from presentation.transport.ws_gateway import WsGateway

pytestmark = pytest.mark.thread_unsafe


@dataclass
class _Desk:
    config: AppConfig
    settings: SettingsLease
    projects: BrowserProjects
    access: BrowserAccess
    stopped: list[str] = field(default_factory=list)
    on_stop: Callable[[], None] = lambda: None

    async def stop(self, project_id: str) -> None:
        self.stopped.append(project_id)
        self.on_stop()

    def current(self) -> BrowserWorkspace:
        workspace = self.projects.workspace
        assert workspace is not None
        return workspace

    def principal(self) -> Principal:
        return Principal(self.access.project_id)


def _password(service: str, name: str) -> str:
    return f"unit-key:{service}:{name}"


@contextmanager
def _desk(tmp_path: Path) -> Generator[_Desk]:
    first = tmp_path / "first"
    first.mkdir()
    (tmp_path / "second").mkdir()
    config = AppConfig(
        settings_path=tmp_path / "data" / "settings.db", read_password=_password,
        project_root=first,
    )
    assert config.settings_path is not None
    config.settings_path.parent.mkdir()
    settings = SettingsLease.open(config.settings_path, config.read_password)
    access = BrowserAccess("local")

    async def stop(project_id: str) -> None:
        await desk.stop(project_id)

    projects = BrowserProjects(
        config, settings, access,
        lambda project: BrowserWorkspace(project, config, settings, WsGateway()), stop,
    )
    desk = _Desk(config, settings, projects, access)
    try:
        projects.select_initial()
        yield desk
    finally:
        settings.close()


def test_failed_switch_keeps_the_current_project_and_its_agents(tmp_path: Path) -> None:
    async def scenario(desk: _Desk) -> None:
        previous, principal = desk.current(), desk.principal()
        _ = await previous.projects.activate(previous.project_id, principal)
        second = tmp_path / "second"
        with desk.settings.connection as settings:
            broken_id = register_root(settings, second, desk.config.settings_path)
        state_dir = state_dir_for(desk.config.settings_path)
        assert state_dir is not None
        broken = project_state_path(state_dir, broken_id)
        broken.parent.mkdir(parents=True)
        _ = broken.write_bytes(b"this is not a database" * 400)

        with pytest.raises(AconsoleError, match="Could not open project"):
            _ = await desk.projects.open(principal, OpenWorkspaceParams(root=str(second)))

        assert desk.stopped == []
        assert desk.current() is previous
        assert previous.is_open()
        assert desk.access.project_id == previous.project_id
        assert selected_root(desk.settings.connection) is None
        await previous.close_before(0.0)

    with _desk(tmp_path) as desk:
        asyncio.run(scenario(desk))


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_switch_opens_the_new_project_before_stopping_the_old(
    tmp_path: Path, cleanup_fails: bool,
) -> None:
    async def scenario(desk: _Desk) -> None:
        previous, principal = desk.current(), desk.principal()
        _ = await previous.projects.activate(previous.project_id, principal)
        second = tmp_path / "second"

        def on_stop() -> None:
            assert desk.current() is not previous
            assert desk.current().is_open()
            if cleanup_fails:
                raise RuntimeError("the agent did not stop")

        desk.on_stop = on_stop
        result = await desk.projects.open(principal, OpenWorkspaceParams(root=str(second)))

        assert desk.stopped == [previous.project_id]
        assert not previous.is_open()
        assert result["project_id"] == desk.access.project_id == desk.current().project_id
        assert selected_root(desk.settings.connection) == second
        await desk.current().close_before(0.0)

    with _desk(tmp_path) as desk:
        asyncio.run(scenario(desk))


def test_session_folder_that_cannot_be_removed_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(path: Path) -> None:
        raise PermissionError(f"refused {path}")

    async def scenario(desk: _Desk) -> None:
        workspace, principal = desk.current(), desk.principal()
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
        await workspace.close_before(0.0)

    with _desk(tmp_path) as desk:
        monkeypatch.setattr(shutil, "rmtree", refuse)
        asyncio.run(scenario(desk))
