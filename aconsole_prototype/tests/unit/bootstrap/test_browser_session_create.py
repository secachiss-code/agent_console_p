"""Sessions of the browser workspace: repeated creation, and where their agents run."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec
import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_sessions import BrowserSessions
from bootstrap.browser_terminal import BrowserTerminals
from bootstrap.browser_terminal_profile import SessionHome
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.settings_lease import SettingsLease
from contracts.browser_command_dto import SessionRefParams
from contracts.command_dto import CatchupParams, CreateSessionParams, PtyCreateParams
from contracts.snapshot_dto import SessionSnapshot
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.browser_setup_store import insert_profile
from infrastructure.persistence.local_workspace import list_sessions, register_root
from infrastructure.persistence.session_profile_store import store_profile
from presentation.transport.ws_gateway import WsGateway

pytestmark = pytest.mark.thread_unsafe


def _password(_service: str, _name: str) -> str:
    return "unit-key"


@final
class _Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "project"
        self.root.mkdir(exist_ok=True)
        path = tmp_path / "data" / "settings.db"
        path.parent.mkdir(exist_ok=True)
        config = AppConfig(settings_path=path, read_password=_password)
        self.epoch = config.epoch
        self.settings = SettingsLease.open(path, config.read_password)
        with self.settings.connection as settings:
            self.project = register_root(settings, self.root, path)
            _ = insert_profile(settings, "claude", Path("/bin/true"))
        self.space = BrowserWorkspace(
            self.project, self.root, config, self.settings, WsGateway())
        self.who = Principal(self.project, "local")

    async def __aenter__(self) -> _Rig:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.space.close_before(0.0)
        self.settings.close()

    async def create(self, request: str = "req-1", profile: str = "claude") -> str:
        reply = await self.space.create_session(self.who, CreateSessionParams(
            project_id=self.project, request_id=request, title="Work", profile_id=profile))
        session = reply["session"]
        assert isinstance(session, SessionSnapshot)
        return session.session_id

    async def sessions(self) -> list[str]:
        resources = await self.space.projects.activate(self.project, self.who)
        return [row.session_id for row in list_sessions(resources.reads, self.project)]

    async def profile(self, session_id: str) -> str | None:
        return (await self.space.terminal_home(self.who, session_id, self.root)).profile

    def created_events(self) -> int:
        """What a client that reconnects receives from the event history."""
        reply = self.space.events(self.who, CatchupParams(since_seq=0, epoch=self.epoch))
        return msgspec.json.encode(reply).count(b'"session.created"')

    def folders(self) -> list[str]:
        return [path.name for path in (self.root / ".aconsole" / "worktrees").iterdir()]


def test_repeat_after_delete_is_refused_and_creates_nothing(tmp_path: Path) -> None:
    async def before_restart() -> None:
        async with _Rig(tmp_path) as rig:
            session_id = await rig.create()
            assert await rig.create() == session_id
            _ = await rig.space.sessions.delete(rig.who, SessionRefParams(session_id=session_id))
            await refused(rig)

    async def refused(rig: _Rig) -> None:
        with pytest.raises(AconsoleError) as error:
            _ = await rig.create()
        assert error.value.details["check"] == "session_deleted"
        assert await rig.sessions() == []
        assert rig.folders() == []

    asyncio.run(before_restart())

    async def after_restart() -> None:
        async with _Rig(tmp_path) as rig:
            await refused(rig)

    asyncio.run(after_restart())


def _fail_once[**P, R](original: Callable[P, R]) -> Callable[P, R]:
    failed = False

    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        nonlocal failed
        if not failed:
            failed = True
            raise sqlite3.OperationalError("injected")
        return original(*args, **kwargs)

    return wrapper


@pytest.mark.parametrize("broken", ["profile", "event"])
def test_repeat_after_a_failure_completes_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str,
) -> None:
    if broken == "profile":
        monkeypatch.setattr("infrastructure.persistence.session_create_uow.store_profile",
                            _fail_once(store_profile))
    else:
        monkeypatch.setattr(BrowserSessions, "publish", _fail_once(BrowserSessions.publish))

    async def scenario() -> None:
        async with _Rig(tmp_path) as rig:
            with pytest.raises(sqlite3.OperationalError, match="injected"):
                _ = await rig.create()
            assert len(await rig.sessions()) == (0 if broken == "profile" else 1)
            assert rig.created_events() == 0

            session_id = await rig.create()
            assert await rig.sessions() == [session_id]
            assert await rig.profile(session_id) == "claude"
            assert rig.created_events() == 1
            assert await rig.create() == session_id
            assert rig.created_events() == 1

    asyncio.run(scenario())


def test_lost_connection_does_not_lose_the_event(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with _Rig(tmp_path) as rig:
            request = asyncio.create_task(rig.create())
            await asyncio.sleep(0)
            _ = request.cancel()
            _ = await asyncio.gather(request, return_exceptions=True)
            async with asyncio.timeout(10):
                while rig.created_events() == 0:
                    await asyncio.sleep(0.01)
            (session_id,) = await rig.sessions()
            assert await rig.profile(session_id) == "claude"

    asyncio.run(scenario())


def test_agents_of_two_sessions_share_the_project_root(tmp_path: Path) -> None:
    """The working model of 0.2.x: a session separates agents, not their files."""
    agent = tmp_path / "agent"
    _ = agent.write_text('#!/bin/sh\npwd > "where-$$"\nexec sleep 60\n')
    agent.chmod(0o755)

    async def scenario() -> None:
        async with _Rig(tmp_path) as rig:
            with rig.settings.connection as settings:
                _ = insert_profile(settings, "fake", agent)

            async def home(who: Principal, session_id: str) -> SessionHome:
                return await rig.space.terminal_home(who, session_id, rig.root)

            terminals = BrowserTerminals(home, rig.settings, None, local=True)
            try:
                for request in ("req-1", "req-2"):
                    session_id = await rig.create(request, "fake")
                    # No profile in the request: it comes from the session's own row.
                    status = await terminals.start(
                        rig.who, PtyCreateParams(session_id=session_id, cols=80, rows=24))
                    assert status["profile_id"] == "fake"
                async with asyncio.timeout(10):
                    while len(seen := _seen(rig.root)) < 2:
                        await asyncio.sleep(0.02)
                assert seen == [str(rig.root)] * 2
            finally:
                await terminals.close_before(0.0)

    asyncio.run(scenario())


def _seen(root: Path) -> list[str]:
    return [text for path in root.glob("where-*") if (text := path.read_text().strip())]
