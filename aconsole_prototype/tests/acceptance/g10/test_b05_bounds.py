"""B05, bounds: no stage of the stop or of a failed start is waited for past its window.

A late stage that hangs, and a stage that keeps waiting after it was
cancelled, both end with 124 while the later owners still close in order. A
second signal adds no second close. A failed bind after the browser services
were created releases them once and returns 1. A command that arrives on an
already open WebSocket after the stop began is refused with ``SERVER_BUSY``.
A real process with a stuck stage and a stuck thread exits in its window.
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, final, override

import pytest
from tests.unit.bootstrap.daemon_socket import DaemonSocket, cookie

from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer
from bootstrap.bounded_stages import GRACE_S
from bootstrap.daemon import EXIT_SHUTDOWN_ERROR, EXIT_SHUTDOWN_TIMEOUT, serve_until_signal
from bootstrap.loopback_gateway import LoopbackGateway
from presentation.transport.ws_gateway import WsGateway

pytestmark = pytest.mark.thread_unsafe

_TIMEOUT = 0.3
_SLACK = 1.0


def _password(_service: str, _name: str) -> str:
    return "b05-bounds"


@final
class _Gateway(LoopbackGateway):
    def __init__(self, events: list[str]) -> None:
        super().__init__(WsGateway(allowed_origins={"http://127.0.0.1"}))
        self.events: list[str] = events
        self.close_calls: int = 0

    @override
    async def stop_accepting(self) -> None:
        if "stop_accepting" not in self.events:
            self.events.append("stop_accepting")
        await super().stop_accepting()

    @override
    async def aclose(self) -> None:
        self.close_calls += 1
        if self.close_calls == 1:
            self.events.append("e0")
        await super().aclose()


@dataclass
class _Owner:
    """``hang`` waits until cancelled; ``stubborn`` ignores the cancel until ``release``."""

    name: str
    events: list[str]
    hang: bool = False
    stubborn: bool = False
    calls: int = 0
    release: asyncio.Event = field(default_factory=asyncio.Event)

    async def close_before(self, deadline: float) -> None:
        del deadline
        self.calls += 1
        self.events.append(self.name)
        if not (self.hang or self.stubborn):
            return
        try:
            _ = await asyncio.Event().wait()
        except asyncio.CancelledError:
            if not self.stubborn:
                raise
            _ = await self.release.wait()


async def _serve(owners: tuple[_Owner, _Owner, _Owner], tmp_path: Path, *, signals: int = 1,
                 ) -> tuple[int, float, list[str]]:
    events = owners[0].events
    container = AppContainer.boot()
    container.e3, container.e2, container.e1 = owners
    gateway = _Gateway(events)
    config = AppConfig(settings_path=tmp_path / "settings.db", read_password=_password)
    _ = await container.start_e0(config, gateway)
    serve = asyncio.create_task(serve_until_signal(
        config, container=container, shutdown_timeout=_TIMEOUT))
    await asyncio.sleep(0.05)
    started = time.monotonic()
    for _ in range(signals):
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0.02)
    code = await asyncio.wait_for(serve, 10)
    lasted = time.monotonic() - started
    assert gateway.close_calls == 1
    runtime = container.runtime
    assert runtime is not None and runtime.closed
    return code, lasted, events


def test_late_stage_that_hangs_is_cancelled_and_e0_still_closes(tmp_path: Path) -> None:
    async def scenario() -> None:
        events: list[str] = []
        owners = (_Owner("e3", events), _Owner("e2", events), _Owner("e1", events, hang=True))
        code, lasted, _ = await _serve(owners, tmp_path)
        assert code == EXIT_SHUTDOWN_TIMEOUT
        assert events == ["stop_accepting", "e3", "e2", "e1", "e0"]
        assert lasted < _TIMEOUT + GRACE_S + _SLACK

    asyncio.run(scenario())


def test_stage_that_waits_after_cancel_does_not_hold_the_stop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    async def scenario() -> None:
        events: list[str] = []
        stubborn = _Owner("e3", events, stubborn=True)
        owners = (stubborn, _Owner("e2", events), _Owner("e1", events))
        try:
            code, lasted, _ = await _serve(owners, tmp_path, signals=2)
            assert code == EXIT_SHUTDOWN_TIMEOUT
            assert events == ["stop_accepting", "e3", "e2", "e1", "e0"]
            assert tuple(owner.calls for owner in owners) == (1, 1, 1)
            assert lasted < _TIMEOUT + GRACE_S + _SLACK
        finally:
            stubborn.release.set()
            await asyncio.sleep(0)

    asyncio.run(scenario())
    err = capsys.readouterr().err
    assert "still running after the shutdown deadline" in err and "_Owner" in err


def test_failed_bind_after_services_releases_them_once(tmp_path: Path) -> None:
    async def scenario() -> None:
        (tmp_path / "data").mkdir()
        _ = (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
        taken = socket.socket()
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = int(taken.getsockname()[1])  # pyright: ignore[reportAny]
        config = AppConfig(settings_path=tmp_path / "data" / "settings.db", client_dir=tmp_path,
                           read_password=_password, port=port)
        container = AppContainer.boot()
        try:
            started = time.monotonic()
            code = await serve_until_signal(config, container=container, shutdown_timeout=2.0)
            assert code == EXIT_SHUTDOWN_ERROR
            assert time.monotonic() - started < 2.0 + GRACE_S + _SLACK
            assert container.runtime is None and container.e1 is None
        finally:
            taken.close()
        # Nothing of the first attempt holds the settings: a second start works.
        again = AppContainer.boot()
        runtime = await again.start_e0(AppConfig(
            settings_path=tmp_path / "data" / "settings.db", client_dir=tmp_path,
            read_password=_password))
        assert runtime.ready
        await again.aclose()

    asyncio.run(scenario())


def test_open_websocket_gets_server_busy_once_the_stop_began(tmp_path: Path) -> None:
    async def scenario() -> None:
        (tmp_path / "data").mkdir()
        (tmp_path / "one").mkdir()
        _ = (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
        container = AppContainer.boot()
        runtime = await container.start_e0(AppConfig(
            settings_path=tmp_path / "data" / "settings.db", client_dir=tmp_path,
            read_password=_password, local_agents=True))
        access = await asyncio.to_thread(cookie, runtime.port)
        try:
            control = await DaemonSocket.connect(runtime.port, access, "local")
            assert isinstance(control, DaemonSocket)
            opened = await control.call("workspace.open", root=str(tmp_path / "one"))
            project = str(_result(opened)["project_id"])
            epoch = next(str(row["epoch"]) for row in _rows(await control.call("project.list"))
                         if row["project_id"] == project)
            inside = await DaemonSocket.connect(runtime.port, access, project, epoch)
            assert isinstance(inside, DaemonSocket)
            assert "result" in await inside.call("project.touch")

            await container.stop_accepting()
            assert not runtime.ready
            for reply in (await control.call("project.list"),
                          await control.call("workspace.open", root=str(tmp_path / "one")),
                          await inside.call("project.touch")):
                error = cast(dict[str, object], reply["error"])
                assert error["code"] == -32000
                assert "shutting_down" in str(error)
            control.close()
            inside.close()
        finally:
            await container.aclose()

    asyncio.run(scenario())


_PROCESS = textwrap.dedent('''
    import asyncio, os, signal, sys, threading, time
    from bootstrap import daemon
    from bootstrap.app_config import AppConfig
    from bootstrap.app_container import AppContainer

    class Stuck:
        async def close_before(self, deadline):
            while True:
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    continue

    def boot():
        container = AppContainer.boot()
        container.e3 = Stuck()
        return container

    daemon._boot_container = boot
    threading.Thread(target=time.sleep, args=(60,)).start()
    async def kick():
        await asyncio.sleep(0.3)
        os.kill(os.getpid(), signal.SIGTERM)
    async def run():
        asyncio.get_running_loop().create_task(kick())
        return await daemon._serve_process(AppConfig(
            settings_path=__import__("pathlib").Path(sys.argv[1]),
            read_password=lambda *_: "b05"))
    sys.exit(asyncio.run(run()))
''')


def test_process_with_a_stuck_stage_and_thread_exits_in_its_window(tmp_path: Path) -> None:
    env = {**os.environ, "ACONSOLE_SHUTDOWN_TIMEOUT": "0.5",
           "PYTHONPATH": os.pathsep.join(sys.path)}
    started = time.monotonic()
    # Fixed interpreter and inline test script; arguments never pass through a shell.
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _PROCESS, str(tmp_path / "settings.db")],
        env=env, capture_output=True, text=True, timeout=20, check=False)
    lasted = time.monotonic() - started
    assert done.returncode == EXIT_SHUTDOWN_TIMEOUT, done.stderr
    assert "still running after the shutdown deadline" in done.stderr
    # Interpreter start and the 0.3 s before the signal come on top of the window.
    assert lasted < 0.3 + 0.5 + GRACE_S + 3.0


def _result(reply: dict[str, object]) -> dict[str, object]:
    result = reply["result"]
    assert isinstance(result, dict)
    return cast(dict[str, object], result)


def _rows(reply: dict[str, object]) -> list[dict[str, object]]:
    rows = reply["result"]
    assert isinstance(rows, list)
    return cast(list[dict[str, object]], rows)


__all__: list[str] = []
