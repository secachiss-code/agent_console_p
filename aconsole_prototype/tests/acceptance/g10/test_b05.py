"""B05: finish active resources in reverse order after a stop signal.

The normal scenario starts a real E0 listener with one live WebSocket, two real
E1 projects, and a helper process inside a real PTY. A SIGTERM stops admitting
first; a second SIGTERM during the same cleanup adds no second outcome. E3, E2,
E1, and E0 are then observed in that order, the helper is reaped, and the port
can be bound again. Separate cases prove that an E2 failure still lets E1/E0
close, an expired deadline returns the timeout code, and partial startup closes
only the owners that already exist.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import override

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer
from bootstrap.daemon import (
    EXIT_SHUTDOWN_ERROR,
    EXIT_SHUTDOWN_TIMEOUT,
    serve_until_signal,
)
from bootstrap.e0_runtime import E0Runtime
from bootstrap.loopback_gateway import LoopbackGateway
from bootstrap.project_lifecycle import ProjectLifecycle
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio
from presentation.transport.ws_gateway import WsGateway

_PROJECTS = ("A", "B")
_SESSION = "ses-b05"
_ORIGIN = "http://127.0.0.1"
_HEADER_VALUE = "token-b05"
_TIMEOUT = 5.0


class _LocalLauncher:
    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        async with asyncio.timeout_at(deadline):
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=target.worktree,
                stdin=stdio.stdin,
                stdout=stdio.stdout,
                stderr=stdio.stderr,
                start_new_session=True,
            )


class _RecordingGateway(LoopbackGateway):
    def __init__(self, events: list[str]) -> None:
        super().__init__(WsGateway(allowed_origins={_ORIGIN}))
        self.events: list[str] = events
        self.stop_calls: int = 0
        self.close_calls: int = 0

    @override
    async def stop_accepting(self) -> None:
        if self.stop_calls == 0:
            self.events.append("stop_accepting")
        self.stop_calls += 1
        await super().stop_accepting()

    @override
    async def aclose(self) -> None:
        if self.close_calls == 0:
            self.events.append("e0")
        self.close_calls += 1
        await super().aclose()


@dataclass
class _Owner:
    name: str
    events: list[str]
    action: Callable[[float], Awaitable[None]] | None = None
    delay: float = 0.0
    fail: bool = False
    hang: bool = False
    calls: int = 0

    async def close_before(self, deadline: float) -> None:
        self.calls += 1
        self.events.append(self.name)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.hang:
            _ = await asyncio.Event().wait()
        if self.action is not None:
            await self.action(deadline)
        if self.fail:
            raise RuntimeError("injected E2 shutdown failure")


@dataclass
class _Stack:
    container: AppContainer
    gateway: _RecordingGateway
    manager: PtyManager
    lifecycle: ProjectLifecycle
    registry: ProjectDbRegistry
    resources: dict[str, ProjectResources]
    runtime_dir: Path
    config: AppConfig
    helper: asyncio.subprocess.Process
    events: list[str]
    owners: tuple[_Owner, _Owner, _Owner]


@pytest.mark.thread_unsafe
def test_sigterm_stops_accepting_then_closes_e3_e2_e1_e0(tmp_path: Path) -> None:
    asyncio.run(_normal_sigterm(tmp_path))


@pytest.mark.thread_unsafe
def test_e2_failure_does_not_skip_e1_e0_and_the_helper_is_reaped(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asyncio.run(_failed_e2(tmp_path))
    assert "injected E2 shutdown failure" in capsys.readouterr().err


@pytest.mark.thread_unsafe
def test_expired_deadline_returns_the_diagnostic_timeout_after_reap(
    tmp_path: Path,
) -> None:
    asyncio.run(_timeout_shutdown(tmp_path))


@pytest.mark.thread_unsafe
def test_partial_startup_closes_only_owners_that_were_created() -> None:
    asyncio.run(_partial_startup())


async def _normal_sigterm(tmp_path: Path) -> None:
    stack = await _build_stack(tmp_path, e3_delay=0.2)
    serve: asyncio.Task[int] | None = None
    reader: asyncio.StreamReader | None = None
    writer: asyncio.StreamWriter | None = None
    try:
        serve = await _start_serving(stack, _TIMEOUT)
        runtime = await _wait_ready(stack.container)
        reader, writer = await _ws_connect(runtime.host, runtime.port)
        assert stack.helper.returncode is None
        assert stack.lifecycle.active_project_ids == _PROJECTS

        os.kill(os.getpid(), signal.SIGTERM)
        await _until(lambda: "e3" in stack.events)
        os.kill(os.getpid(), signal.SIGTERM)
        code = await asyncio.wait_for(serve, 2 * _TIMEOUT)

        assert code == 0
        assert stack.events == ["stop_accepting", "e3", "e2", "e1", "e0"]
        assert tuple(owner.calls for owner in stack.owners) == (1, 1, 1)
        assert stack.gateway.stop_calls == 1
        assert stack.gateway.close_calls == 1
        assert stack.helper.returncode is not None
        assert _reaped(stack.helper.pid)
        assert stack.lifecycle.active_project_ids == ()
        for project_id in _PROJECTS:
            assert stack.registry.get(project_id) is None
            resources = stack.resources[project_id]
            assert resources.writer.stopped_accepting()
            _assert_pool_closed(resources)
        assert runtime.closed
        assert not runtime.ready
        assert await asyncio.wait_for(reader.read(1), _TIMEOUT) == b""
        await _rebind(runtime.host, runtime.port)
    finally:
        if serve is not None and not serve.done():
            _ = serve.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                _ = await serve
        if writer is not None:
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
        await _cleanup(stack)


async def _failed_e2(tmp_path: Path) -> None:
    stack = await _build_stack(tmp_path, e2_fail=True)
    serve: asyncio.Task[int] | None = None
    try:
        serve = await _start_serving(stack, _TIMEOUT)
        _ = await _wait_ready(stack.container)
        os.kill(os.getpid(), signal.SIGTERM)
        code = await asyncio.wait_for(serve, 2 * _TIMEOUT)

        assert code == EXIT_SHUTDOWN_ERROR
        assert stack.events == ["stop_accepting", "e3", "e2", "e1", "e0"]
        assert stack.helper.returncode is not None
        assert _reaped(stack.helper.pid)
        assert stack.lifecycle.active_project_ids == ()
        assert stack.gateway.close_calls == 1
    finally:
        if serve is not None and not serve.done():
            _ = serve.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                _ = await serve
        await _cleanup(stack)


async def _timeout_shutdown(tmp_path: Path) -> None:
    stack = await _build_stack(tmp_path, e3_hang=True)
    serve: asyncio.Task[int] | None = None
    try:
        serve = await _start_serving(stack, 0.2)
        _ = await _wait_ready(stack.container)
        os.kill(os.getpid(), signal.SIGTERM)
        code = await asyncio.wait_for(serve, 2 * _TIMEOUT)

        assert code == EXIT_SHUTDOWN_TIMEOUT
        assert stack.events == ["stop_accepting", "e3", "e2", "e1", "e0"]
        assert stack.helper.returncode is not None
        assert _reaped(stack.helper.pid)
        assert stack.lifecycle.active_project_ids == ()
        assert stack.gateway.close_calls == 1
    finally:
        if serve is not None and not serve.done():
            _ = serve.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                _ = await serve
        await _cleanup(stack)


async def _partial_startup() -> None:
    events: list[str] = []
    container = AppContainer.boot()
    owners = (
        _Owner("e3", events),
        _Owner("e2", events),
        _Owner("e1", events),
    )
    container.e3, container.e2, container.e1 = owners

    code = await serve_until_signal(
        AppConfig(),
        container=container,
        shutdown_timeout=_TIMEOUT,
    )

    assert code == EXIT_SHUTDOWN_ERROR
    assert events == ["e3", "e2", "e1"]
    assert tuple(owner.calls for owner in owners) == (1, 1, 1)
    assert container.runtime is None


async def _build_stack(
    tmp_path: Path,
    *,
    e3_delay: float = 0.0,
    e3_hang: bool = False,
    e2_fail: bool = False,
) -> _Stack:
    databases = _databases(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    registry = ProjectDbRegistry(databases.__getitem__, runtime_dir)
    lifecycle = ProjectLifecycle(registry)
    resources: dict[str, ProjectResources] = {}
    for project_id in _PROJECTS:
        resources[project_id] = await lifecycle.activate(
            project_id,
            Principal(project_id=project_id),
        )

    manager = PtyManager()
    handle = await manager.start(_SESSION, lambda sink: _pty_session(tmp_path, sink))
    child = manager.get_session(_SESSION, handle.pty_id).child
    assert child is not None

    events: list[str] = []
    gateway = _RecordingGateway(events)

    async def stop_pty(deadline: float) -> None:
        del deadline
        _ = await asyncio.wait_for(manager.stop(_SESSION), _TIMEOUT)

    owners = (
        _Owner("e3", events, delay=e3_delay, hang=e3_hang),
        _Owner("e2", events, action=stop_pty, fail=e2_fail),
        _Owner("e1", events, action=lifecycle.close_before),
    )
    container = AppContainer.boot()
    container.e3, container.e2, container.e1 = owners
    config = AppConfig(
        settings_path=tmp_path / "settings.db",
        read_password=_password,
    )
    _ = await container.start_e0(config, gateway)
    return _Stack(
        container=container,
        gateway=gateway,
        manager=manager,
        lifecycle=lifecycle,
        registry=registry,
        resources=resources,
        runtime_dir=runtime_dir,
        config=config,
        helper=child,
        events=events,
        owners=owners,
    )


async def _cleanup(stack: _Stack) -> None:
    if stack.helper.returncode is None:
        with contextlib.suppress(Exception):
            _ = await asyncio.wait_for(stack.manager.stop(_SESSION), _TIMEOUT)
    for project_id in _PROJECTS:
        with contextlib.suppress(Exception):
            await stack.lifecycle.deactivate(project_id)
        with contextlib.suppress(Exception):
            await stack.registry.close(project_id)
    await stack.container.aclose()
    _rmtree(stack.runtime_dir)


def _pty_session(tmp_path: Path, sink: Callable[[bytes], None]) -> PtySession:
    target = build_target(
        "agent",
        tmp_path,
        runtime_mounts=(),
        allowed_programs=frozenset(),
    )
    spec = IsolatedPtyLaunch(
        _LocalLauncher(),
        target,
        (sys.executable, "-c", "import time; time.sleep(30)"),
        asyncio.get_running_loop().time() + _TIMEOUT,
    )
    return PtySession(spec, sink)


async def _start_serving(stack: _Stack, timeout: float) -> asyncio.Task[int]:
    task = asyncio.create_task(
        serve_until_signal(
            stack.config,
            container=stack.container,
            shutdown_timeout=timeout,
        )
    )
    await asyncio.sleep(0)
    return task


async def _wait_ready(container: AppContainer) -> E0Runtime:
    async with asyncio.timeout(_TIMEOUT):
        while container.runtime is None or not container.runtime.ready:
            await asyncio.sleep(0.005)
    runtime = container.runtime
    assert runtime is not None
    return runtime


async def _until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(_TIMEOUT):
        while not predicate():
            await asyncio.sleep(0.005)


async def _ws_connect(
    host: str,
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection(host, port)
    key = base64.b64encode(b"0123456789abcdef").decode("ascii")
    request = (
        f"GET /ws?project_id={_PROJECTS[0]} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"Origin: {_ORIGIN}\r\n"
        f"X-Aconsole-Token: {_HEADER_VALUE}\r\n\r\n"
    )
    writer.write(request.encode("ascii"))
    await writer.drain()
    header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _TIMEOUT)
    assert b" 101 " in header
    return reader, writer


async def _rebind(host: str, port: int) -> None:
    server = await asyncio.start_server(_discard, host, port)
    server.close()
    await server.wait_closed()


async def _discard(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    del reader
    writer.close()
    await writer.wait_closed()


def _databases(tmp_path: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for project_id in _PROJECTS:
        root = tmp_path / f"project-{project_id}"
        root.mkdir()
        found[project_id] = root / "state.db"
    return found


def _runtime_dir(tmp_path: Path) -> Path:
    shared_memory = Path("/dev/shm")
    if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
        return Path(tempfile.mkdtemp(prefix="aconsole-b05-", dir=shared_memory))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    return runtime


def _reaped(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _assert_pool_closed(resources: ProjectResources) -> None:
    with pytest.raises(RuntimeError, match="read pool is closed"):
        with resources.read_pool.connection():
            raise AssertionError("closed pool lent a connection")


def _rmtree(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def _password(service: str, account: str) -> str | None:
    del service, account
    return "b05-settings-password"


__all__: list[str] = []
