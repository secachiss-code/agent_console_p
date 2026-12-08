"""P04: deliver PTY input once, with a bounded queue and write backpressure."""

from __future__ import annotations

import asyncio
import errno
import os
import sys
from collections.abc import Buffer, Callable
from pathlib import Path

import pytest

from infrastructure.pty.pty_error import PtyError
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio

_KIND = "agent"
_TIMEOUT = 2.0
_ARGV = (sys.executable, "-c", "import time; time.sleep(30)")
type _Output = Callable[[bytes], None]


def test_partial_writes_deliver_abcdef_once(tmp_path: Path) -> None:
    asyncio.run(_partial_abcdef(tmp_path))


def test_full_input_queue_rejects_the_new_chunk(tmp_path: Path) -> None:
    asyncio.run(_bounded_queue(tmp_path))


def test_close_removes_the_writer_callback(tmp_path: Path) -> None:
    asyncio.run(_close_drops_writer(tmp_path))


# The EBADF assertion needs the process descriptor number to stay unused.
@pytest.mark.thread_unsafe
def test_failed_write_closes_the_master(tmp_path: Path) -> None:
    asyncio.run(_write_error_closes(tmp_path))


async def _partial_abcdef(tmp_path: Path) -> None:
    script = _Script((2, None, 2, 2))
    session = _session(tmp_path, _ignore, input_limit=64)
    try:
        _ = await asyncio.wait_for(session.start(write=script), _TIMEOUT)
        master = session.master_fd
        child = session.child
        assert master is not None
        assert child is not None
        assert os.get_blocking(master) is False
        session.write_input(b"abcdef")
        assert script.windows == [b"abcdef", b"cdef"]
        assert bytes(script.accepted) == b"ab"
        assert script.fds == [master, master]
        await _writable_turn()
        assert script.windows == [b"abcdef", b"cdef", b"cdef", b"ef"]
        assert bytes(script.accepted) == b"abcdef"
        assert script.fds == [master, master, master, master]
        assert all(not window.startswith(b"ab") for window in script.windows[1:])
        assert child.returncode is None
        assert asyncio.get_running_loop().remove_writer(master) is False
        await _writable_turn()
        assert bytes(script.accepted) == b"abcdef"
        assert script.windows == [b"abcdef", b"cdef", b"cdef", b"ef"]
    finally:
        await _stop(session)


async def _bounded_queue(tmp_path: Path) -> None:
    gate = _Gate()
    session = _session(tmp_path, _ignore, input_limit=4)
    try:
        _ = await asyncio.wait_for(session.start(write=gate), _TIMEOUT)
        with pytest.raises(PtyError, match="PTY input queue is full"):
            session.write_input(b"abcde")
        assert gate.windows == []
        session.write_input(b"ab")
        session.write_input(b"c")
        with pytest.raises(PtyError, match="PTY input queue is full"):
            session.write_input(b"xy")
        session.write_input(b"d")
        with pytest.raises(PtyError, match="PTY input queue is full"):
            session.write_input(b"z")
        assert gate.windows == [b"ab", b"abc", b"abcd"]
        gate.release = True
        await _writable_turn()
        assert bytes(gate.accepted) == b"abcd"
        assert gate.windows == [b"ab", b"abc", b"abcd", b"abcd"]
        session.write_input(b"z")
        assert bytes(gate.accepted) == b"abcdz"
        assert gate.windows == [b"ab", b"abc", b"abcd", b"abcd", b"z"]
    finally:
        await _stop(session)


async def _close_drops_writer(tmp_path: Path) -> None:
    gate = _Gate()
    session = _session(tmp_path, _ignore, input_limit=8)
    try:
        _ = await asyncio.wait_for(session.start(write=gate), _TIMEOUT)
        master = session.master_fd
        assert master is not None
        session.write_input(b"pq")
        seen = list(gate.windows)
        assert seen == [b"pq"]
        session.close()
        gate.release = True
        loop = asyncio.get_running_loop()
        assert loop.remove_writer(master) is False
        assert loop.remove_reader(master) is False
        with pytest.raises(PtyError, match="PTY is closed"):
            session.write_input(b"rs")
        await _writable_turn()
        assert gate.windows == seen
        assert bytes(gate.accepted) == b""
        session.close()
        with pytest.raises(PtyError, match="PTY is closed"):
            session.write_input(b"rs")
    finally:
        await _stop(session)


async def _write_error_closes(tmp_path: Path) -> None:
    session = _session(tmp_path, _ignore, input_limit=8)
    try:
        _ = await asyncio.wait_for(session.start(write=_fail_write), _TIMEOUT)
        master = session.master_fd
        assert master is not None
        with pytest.raises(PtyError, match="PTY is closed") as caught:
            session.write_input(b"hi")
        assert isinstance(caught.value.__cause__, OSError)
        assert session.master_fd is None
        _closed(master)
        loop = asyncio.get_running_loop()
        assert loop.remove_writer(master) is False
        assert loop.remove_reader(master) is False
        with pytest.raises(PtyError, match="PTY is closed"):
            session.write_input(b"hi")
    finally:
        await _stop(session)


class _Script:
    """Accept a prefix, then block, then accept the following prefixes."""

    def __init__(self, steps: tuple[int | None, ...]) -> None:
        self._steps: list[int | None] = list(steps)
        self.windows: list[bytes] = []
        self.accepted: bytearray = bytearray()
        self.fds: list[int] = []

    def __call__(self, fd: int, data: Buffer) -> int:
        window = bytes(data)
        self.windows.append(window)
        self.fds.append(fd)
        if not self._steps:
            raise AssertionError(f"unexpected write {window!r}")
        step = self._steps.pop(0)
        if step is None:
            raise BlockingIOError(errno.EAGAIN, "temporary block")
        taken = window[:step]
        self.accepted.extend(taken)
        return len(taken)


class _Gate:
    """Hold every write until ``release`` is set, then accept the whole view."""

    def __init__(self) -> None:
        self.windows: list[bytes] = []
        self.accepted: bytearray = bytearray()
        self.release: bool = False

    def __call__(self, fd: int, data: Buffer) -> int:
        window = bytes(data)
        self.windows.append(window)
        if not self.release:
            raise BlockingIOError(errno.EAGAIN, "temporary block")
        self.accepted.extend(window)
        return len(window)


def _fail_write(fd: int, data: Buffer) -> int:
    raise OSError(errno.EIO, f"dead master fd={fd} bytes={len(bytes(data))}")


def _session(tmp_path: Path, on_output: _Output, *, input_limit: int) -> PtySession:
    target = build_target("agent", tmp_path, runtime_mounts=(), allowed_programs=frozenset())
    spec = IsolatedPtyLaunch(
        _LocalLauncher(),
        target,
        tuple(_ARGV),
        asyncio.get_running_loop().time() + 5,
    )
    return PtySession(spec, on_output, input_limit=input_limit)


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


def _closed(fd: int) -> None:
    with pytest.raises(OSError) as caught:
        _ = os.fstat(fd)
    assert caught.value.errno == errno.EBADF


def _ignore(_chunk: bytes) -> None:
    return


async def _writable_turn() -> None:
    """Let the loop poll the master and run a writer registered on the previous turn."""
    await asyncio.sleep(0)
    await asyncio.sleep(0)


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
