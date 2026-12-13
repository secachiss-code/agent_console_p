"""Terminals of two projects in one daemon do not mix."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_terminal import BrowserTerminals
from bootstrap.browser_terminal_profile import SessionHome
from contracts.command_dto import PtyCreateParams, PtyStatusParams

pytestmark = pytest.mark.thread_unsafe


def test_terminals_with_one_session_id_belong_to_their_projects(tmp_path: Path) -> None:
    async def scenario() -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        async with WorkspaceRig(tmp_path / "a", "alpha") as a, \
                WorkspaceRig(tmp_path / "b", "beta") as b:
            for rig in (a, b):
                _ = rig.profile("claude", "import time\nopen('ran-here', 'w').close()\n"
                                + "time.sleep(60)\n")
            sessions = {a.project: await a.session("One", "claude"),
                        b.project: await b.session("One", "claude")}
            rigs = {a.project: a, b.project: b}

            async def home(who: Principal, _session: str) -> SessionHome:
                return await rigs[who.project_id].space.terminal_home(
                    who, sessions[who.project_id], rigs[who.project_id].root)

            terminals = BrowserTerminals(home, a.settings, None, local=True)
            request = PtyCreateParams(session_id="same", cols=200, rows=24, profile_id="claude")
            one, two = await asyncio.gather(
                terminals.start(a.who, request), terminals.start(b.who, request))
            assert one["pty_id"] != two["pty_id"]
            async with asyncio.timeout(10):
                while not all((rig.root / "ran-here").exists() for rig in (a, b)):
                    await asyncio.sleep(0.02)

            assert terminals.busy(a.project) and terminals.busy(b.project)
            await terminals.stop_sessions(a.project)
            assert not terminals.busy(a.project) and terminals.busy(b.project)
            status = await terminals.status(b.who, PtyStatusParams(session_id="same"))
            assert status["running"] is True
            await terminals.close_before(asyncio.get_running_loop().time() + 5)
            assert not terminals.busy(b.project)

    asyncio.run(scenario())
