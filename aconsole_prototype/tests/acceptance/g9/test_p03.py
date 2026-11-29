"""P03: read the PTY master until EOF and release both descriptors."""

from __future__ import annotations

import asyncio
import errno
import os
import pty
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildLauncher, ChildStdio

_MARKER = b"ACONSOLE_PTY_MARKER"
_KIND = "agent"
_HOME = "/aconsole/fixture/agent-home"
_TIMEOUT = 2.0
type _Output = Callable[[bytes], None]


@pytest.mark.thread_unsafe
def test_marker_is_read_once_and_descriptors_are_released(tmp_path: Path) -> None:
    asyncio.run(_read_marker(tmp_path))


@pytest.mark.thread_unsafe
def test_spawn_failure_closes_the_pty_pair(tmp_path: Path) -> None:
    asyncio.run(_spawn_failure(tmp_path))


@pytest.mark.thread_unsafe
def test_rejected_environment_opens_no_descriptors(tmp_path: Path) -> None:
    asyncio.run(_rejected_environment(tmp_path))


async def _read_marker(tmp_path: Path) -> None:
    chunks: list[bytes] = []
    opened = _PairLog()
    session = _session(tmp_path, _helper(tmp_path), chunks.append)
    try:
        pid = await session.start(open_pair=opened)
        master, slave = opened.only()
        proc = session.child
        assert session.master_fd == master
        assert proc is not None
        assert proc.pid == pid
        assert os.get_blocking(master) is False
        _closed(slave)
        code = await asyncio.wait_for(session.wait_closed(), _TIMEOUT)
        assert chunks == [_MARKER]
        assert session.ring.snapshot() == _MARKER
        assert asyncio.get_running_loop().remove_reader(master) is False
        _closed(master)
        assert code == 0
        assert proc.returncode == 0
    finally:
        await _stop(session)


async def _spawn_failure(tmp_path: Path) -> None:
    seen: list[int] = []
    opened = _PairLog()

    class FailingLauncher:
        async def launch(
            self,
            target: ExecutionTarget,
            argv: tuple[str, ...],
            *,
            stdio: ChildStdio,
            deadline: float,
        ) -> asyncio.subprocess.Process:
            assert deadline > 0 and argv and target.worktree == tmp_path
            seen.extend((stdio.stdin, stdio.stdout, stdio.stderr))
            raise OSError("injected spawn failure")

    session = _session(tmp_path, _helper(tmp_path), _unused, FailingLauncher())
    try:
        with pytest.raises(OSError, match="injected spawn failure"):
            _ = await asyncio.wait_for(
                session.start(open_pair=opened),
                _TIMEOUT,
            )
        master, slave = opened.only()
        assert seen == [slave, slave, slave]
        _closed(master)
        _closed(slave)
        assert session.master_fd is None
        assert session.child is None
    finally:
        await _stop(session)


async def _rejected_environment(tmp_path: Path) -> None:
    from infrastructure.runtime.isolated_launcher import IsolatedLauncher

    opened = _PairLog()
    session = _session(
        tmp_path, _helper(tmp_path), _unused, IsolatedLauncher(tmp_path / "missing-backend")
    )
    try:
        with pytest.raises(AconsoleError) as caught:
            _ = await asyncio.wait_for(
                session.start(open_pair=opened),
                _TIMEOUT,
            )
        assert caught.value.code == ErrorCode.POLICY_UNSUPPORTED
        for fd in opened.only():
            _closed(fd)
        assert session.master_fd is None
        assert session.child is None
    finally:
        await _stop(session)


def _session(
    tmp_path: Path, argv: Sequence[str], on_output: _Output, launcher: ChildLauncher | None = None
) -> PtySession:
    target = build_target("agent", tmp_path, runtime_mounts=(), allowed_programs=frozenset())
    spec = IsolatedPtyLaunch(
        launcher if launcher is not None else _LocalLauncher(),
        target,
        tuple(argv),
        asyncio.get_running_loop().time() + 5,
    )
    return PtySession(spec, on_output)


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


def _helper(directory: Path) -> list[str]:
    script = directory / "pty_marker_helper.py"
    _ = script.write_text(f"import os\nos.write(1, {repr(_MARKER)})\n", encoding="ascii")
    return [sys.executable, str(script)]


class _PairLog:
    def __init__(self) -> None:
        self._pairs: list[tuple[int, int]] = []

    def __call__(self) -> tuple[int, int]:
        pair = pty.openpty()
        self._pairs.append(pair)
        return pair

    def only(self) -> tuple[int, int]:
        pair = self._pairs[0]
        assert self._pairs == [pair]
        return pair


def _closed(fd: int) -> None:
    with pytest.raises(OSError) as caught:
        _ = os.fstat(fd)
    assert caught.value.errno == errno.EBADF


def _unused(_chunk: bytes) -> None:
    raise AssertionError("output is not expected")


async def _stop(session: PtySession) -> None:
    session.close()
    proc = session.child
    if proc is None:
        return
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    _ = await proc.wait()
