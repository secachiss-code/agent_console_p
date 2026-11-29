"""P06: one PTY lifetime follows one project session."""

from __future__ import annotations

import asyncio
import errno
import os
import sys
from collections.abc import Buffer, Callable
from pathlib import Path
from typing import override

import pytest

import infrastructure.pty.pty_manager as pty_manager_module
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildLauncher, ChildStdio
from infrastructure.runtime.process_wait import terminate_and_reap

_TIMEOUT = 3.0
_M1 = b"ACONSOLE_PTY_ONE"
_M2 = b"ACONSOLE_PTY_TWO"
_M3 = b"ACONSOLE_PTY_THREE"
_EOF = b"ACONSOLE_PTY_EOF"
type _Output = Callable[[bytes], None]


@pytest.mark.thread_unsafe
def test_parallel_start_builds_and_starts_once(tmp_path: Path) -> None:
    asyncio.run(_parallel_start(tmp_path))


@pytest.mark.thread_unsafe
def test_real_helper_keeps_the_child_while_subscribers_change(tmp_path: Path) -> None:
    asyncio.run(_subscriptions(tmp_path))


@pytest.mark.thread_unsafe
def test_stop_is_shared_and_start_waits_for_reap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(_shared_stop(tmp_path, monkeypatch))


@pytest.mark.thread_unsafe
def test_start_failure_leaves_no_registry_entry(tmp_path: Path) -> None:
    asyncio.run(_start_failure(tmp_path))


@pytest.mark.thread_unsafe
def test_natural_eof_forgets_the_entry(tmp_path: Path) -> None:
    asyncio.run(_natural_eof(tmp_path))


@pytest.mark.thread_unsafe
def test_reap_failure_keeps_the_entry_for_another_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(_reap_failure(tmp_path, monkeypatch))


@pytest.mark.thread_unsafe
def test_stop_releases_the_child_master_and_callbacks(tmp_path: Path) -> None:
    asyncio.run(_resource_boundary(tmp_path))


async def _parallel_start(tmp_path: Path) -> None:
    manager = PtyManager()
    counter = _Counter()
    builds: list[PtySession] = []

    def build(sink: _Output) -> PtySession:
        session = _counting_session(tmp_path, _long_argv(), sink, counter)
        builds.append(session)
        return session

    try:
        first, second = await asyncio.gather(
            manager.start("session", build),
            manager.start("session", build),
        )
        assert len(builds) == 1
        assert counter.starts == 1
        assert first == second
        assert first.pty_id == second.pty_id
        assert first.pid == second.pid
        session = manager.get_session("session", first.pty_id)
        assert session.child is not None
        assert session.child.pid == first.pid
    finally:
        _ = await _shutdown(manager, "session")


async def _subscriptions(tmp_path: Path) -> None:
    manager = PtyManager()
    first = _Collector()
    second = _Collector()
    third = _Collector()
    builds = 0

    def build(sink: _Output) -> PtySession:
        nonlocal builds
        builds += 1
        return _session(tmp_path, _helper(tmp_path), sink)

    try:
        handle = await manager.start("session", build)
        first_id = manager.subscribe("session", handle.pty_id, first)
        second_id = manager.subscribe("session", handle.pty_id, second)
        await _until(lambda: first.has(_M1) and second.has(_M1))
        session = manager.get_session("session", handle.pty_id)
        child = session.child
        assert child is not None
        assert child.pid == handle.pid

        manager.unsubscribe("session", first_id)
        held = bytes(first.data)
        session.write_input(b"next\n")
        await _until(lambda: second.has(_M2))
        assert _M2 not in first.data
        assert bytes(first.data) == held
        assert child.pid == handle.pid
        assert child.returncode is None

        reconnect_id = manager.subscribe("session", handle.pty_id, third)
        assert third.data.count(_M1) == 1
        assert third.data.count(_M2) == 1
        session.write_input(b"again\n")
        await _until(lambda: third.has(_M3) and second.has(_M3))
        await asyncio.sleep(0.02)
        assert third.data.count(_M1) == 1
        assert third.data.count(_M2) == 1
        assert third.data.count(_M3) == 1

        manager.unsubscribe("session", reconnect_id)
        manager.unsubscribe("session", second_id)
        assert builds == 1
    finally:
        _ = await _shutdown(manager, "session")


async def _shared_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_reap = terminate_and_reap
    entered = asyncio.Event()
    gate = asyncio.Event()
    calls = 0

    async def slow_reap(process: asyncio.subprocess.Process) -> None:
        nonlocal calls
        calls += 1
        _ = entered.set()
        _ = await gate.wait()
        await real_reap(process)

    monkeypatch.setattr(pty_manager_module, "terminate_and_reap", slow_reap)
    manager = PtyManager()
    builds = 0

    def build(sink: _Output) -> PtySession:
        nonlocal builds
        builds += 1
        return _session(tmp_path, _long_argv(), sink)

    session: PtySession | None = None
    try:
        handle = await manager.start("session", build)
        session = manager.get_session("session", handle.pty_id)
        child = session.child
        assert child is not None
        first_stop = asyncio.create_task(manager.stop("session"))
        _ = await asyncio.wait_for(entered.wait(), _TIMEOUT)
        _ = first_stop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first_stop
        assert builds == 1
        with pytest.raises(RuntimeError, match="PTY is stopping"):
            _ = await manager.start("session", build)
        assert builds == 1

        second_stop = asyncio.create_task(manager.stop("session"))
        gate.set()
        code = await asyncio.wait_for(second_stop, _TIMEOUT)
        assert calls == 1
        assert code == child.returncode
        assert code is not None

        replacement = await manager.start("session", build)
        assert builds == 2
        assert replacement.pty_id != handle.pty_id
        assert replacement.pid != handle.pid
        with pytest.raises(LookupError, match="PTY is unavailable"):
            _ = manager.get_session("session", handle.pty_id)
        assert manager.get_session("session", replacement.pty_id).child is not None
    finally:
        gate.set()
        _ = await _shutdown(manager, "session")


async def _start_failure(tmp_path: Path) -> None:
    manager = PtyManager()
    failures = 0

    def failing(sink: _Output) -> PtySession:
        nonlocal failures
        failures += 1
        return _session(tmp_path, _long_argv(), sink, _FailingLauncher())

    def healthy(sink: _Output) -> PtySession:
        return _session(tmp_path, _long_argv(), sink)

    try:
        with pytest.raises(OSError, match="injected spawn failure"):
            _ = await manager.start("session", failing)
        assert failures == 1
        assert await manager.stop("session") is None
        handle = await manager.start("session", healthy)
        assert handle.pid > 0
        assert manager.get_session("session", handle.pty_id).child is not None
    finally:
        _ = await _shutdown(manager, "session")


async def _natural_eof(tmp_path: Path) -> None:
    manager = PtyManager()

    def build(sink: _Output) -> PtySession:
        return _session(tmp_path, _eof(tmp_path), sink)

    def replacement(sink: _Output) -> PtySession:
        return _session(tmp_path, _long_argv(), sink)

    try:
        handle = await manager.start("session", build)
        session = manager.get_session("session", handle.pty_id)
        child = session.child
        assert child is not None
        assert await asyncio.wait_for(session.wait_closed(), _TIMEOUT) == 0
        await _settle()
        assert await manager.stop("session") is None
        with pytest.raises(LookupError, match="PTY is unavailable"):
            _ = manager.get_session("session", handle.pty_id)
        renewed = await manager.start("session", replacement)
        assert renewed.pty_id != handle.pty_id
    finally:
        _ = await _shutdown(manager, "session")


async def _reap_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_reap = terminate_and_reap
    calls = 0

    async def flaky(process: asyncio.subprocess.Process) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("injected reap failure")
        await real_reap(process)

    monkeypatch.setattr(pty_manager_module, "terminate_and_reap", flaky)
    manager = PtyManager()

    def build(sink: _Output) -> PtySession:
        return _session(tmp_path, _long_argv(), sink)

    try:
        handle = await manager.start("session", build)
        session = manager.get_session("session", handle.pty_id)
        child = session.child
        assert child is not None
        with pytest.raises(RuntimeError, match="injected reap failure"):
            _ = await manager.stop("session")
        assert calls == 1
        assert session.master_fd is None
        with pytest.raises(LookupError, match="PTY is unavailable"):
            _ = manager.get_session("session", handle.pty_id)

        code = await asyncio.wait_for(manager.stop("session"), _TIMEOUT)
        assert calls == 2
        assert code == child.returncode
        assert code is not None
        assert await manager.stop("session") is None
    finally:
        _ = await _shutdown(manager, "session")


async def _resource_boundary(tmp_path: Path) -> None:
    manager = PtyManager()
    seen = _Collector()

    def build(sink: _Output) -> PtySession:
        return _session(tmp_path, _long_argv(), sink)

    try:
        handle = await manager.start("session", build)
        session = manager.get_session("session", handle.pty_id)
        child = session.child
        master = session.master_fd
        assert child is not None
        assert master is not None
        _ = manager.subscribe("session", handle.pty_id, seen)

        code = await asyncio.wait_for(manager.stop("session"), _TIMEOUT)
        assert code == child.returncode
        assert code is not None
        assert await asyncio.wait_for(child.wait(), _TIMEOUT) == code
        assert session.master_fd is None
        _closed(master)
        loop = asyncio.get_running_loop()
        assert loop.remove_reader(master) is False
        assert loop.remove_writer(master) is False
        with pytest.raises(LookupError, match="PTY is unavailable"):
            _ = manager.get_session("session", handle.pty_id)
        assert await manager.stop("session") is None
        held = bytes(seen.data)
        await _settle()
        assert bytes(seen.data) == held
    finally:
        _ = await _shutdown(manager, "session")


class _Counter:
    def __init__(self) -> None:
        self.starts: int = 0


class _CountingSession(PtySession):
    def __init__(
        self,
        launch: IsolatedPtyLaunch,
        on_output: _Output,
        counter: _Counter,
    ) -> None:
        super().__init__(launch, on_output)
        self._counter: _Counter = counter

    @override
    async def start(
        self,
        *,
        open_pair: Callable[[], tuple[int, int]] | None = None,
        write: Callable[[int, Buffer], int] | None = None,
    ) -> int:
        self._counter.starts += 1
        return await super().start(open_pair=open_pair, write=write)


class _Collector:
    def __init__(self) -> None:
        self.data: bytearray = bytearray()

    def __call__(self, chunk: bytes) -> None:
        self.data.extend(chunk)

    def has(self, marker: bytes) -> bool:
        return marker in self.data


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


class _FailingLauncher:
    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        _ = (target, argv, stdio, deadline)
        raise OSError("injected spawn failure")


def _counting_session(
    tmp_path: Path,
    argv: tuple[str, ...],
    on_output: _Output,
    counter: _Counter,
) -> PtySession:
    target = build_target("agent", tmp_path, runtime_mounts=(), allowed_programs=frozenset())
    spec = IsolatedPtyLaunch(
        _LocalLauncher(),
        target,
        argv,
        asyncio.get_running_loop().time() + 5,
    )
    return _CountingSession(spec, on_output, counter)


def _session(
    tmp_path: Path,
    argv: tuple[str, ...],
    on_output: _Output,
    launcher: ChildLauncher | None = None,
) -> PtySession:
    target = build_target("agent", tmp_path, runtime_mounts=(), allowed_programs=frozenset())
    spec = IsolatedPtyLaunch(
        launcher if launcher is not None else _LocalLauncher(),
        target,
        argv,
        asyncio.get_running_loop().time() + 5,
    )
    return PtySession(spec, on_output)


def _long_argv() -> tuple[str, ...]:
    return (sys.executable, "-c", "import time; time.sleep(30)")


def _helper(tmp_path: Path) -> tuple[str, ...]:
    body = (
        "import os\n"
        "import sys\n"
        "import time\n"
        f"os.write(1, {_M1!r} + b'\\n')\n"
        "sys.stdin.buffer.readline()\n"
        f"os.write(1, {_M2!r} + b'\\n')\n"
        "sys.stdin.buffer.readline()\n"
        f"os.write(1, {_M3!r} + b'\\n')\n"
        "time.sleep(30)\n"
    )
    path = tmp_path / "pty_session_helper.py"
    _ = path.write_text(body, encoding="ascii")
    return (sys.executable, str(path))


def _eof(tmp_path: Path) -> tuple[str, ...]:
    body = f"import os\nos.write(1, {_EOF!r} + b'\\n')\n"
    path = tmp_path / "pty_eof_helper.py"
    _ = path.write_text(body, encoding="ascii")
    return (sys.executable, str(path))


async def _until(predicate: Callable[[], bool], timeout: float = _TIMEOUT) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def _settle() -> None:
    await asyncio.sleep(0)
    await asyncio.sleep(0)


async def _shutdown(manager: PtyManager, session_id: str) -> int | None:
    try:
        return await asyncio.wait_for(manager.stop(session_id), _TIMEOUT)
    except Exception:
        return None


def _closed(fd: int) -> None:
    with pytest.raises(OSError) as caught:
        _ = os.fstat(fd)
    assert caught.value.errno == errno.EBADF
