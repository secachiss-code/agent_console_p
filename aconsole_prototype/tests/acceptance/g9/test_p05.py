"""P05: resize reaches the kernel, and a closed master is left untouched."""

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import pty
import struct
import sys
import termios
from collections.abc import Callable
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
type _Pair = tuple[int, int]


@pytest.mark.thread_unsafe
def test_kernel_geometry_follows_resize_until_the_master_is_closed(tmp_path: Path) -> None:
    asyncio.run(_resize_through_the_kernel(tmp_path))


async def _resize_through_the_kernel(tmp_path: Path) -> None:
    session = _session(tmp_path)
    reused: _Pair | None = None
    try:
        _ = await asyncio.wait_for(session.start(), _TIMEOUT)
        master = session.master_fd
        assert master is not None
        assert os.isatty(master)
        _apply(master, rows=24, cols=80)
        before = _winsize(master)
        assert before == (24, 80)
        session.resize(cols=100, rows=40)
        after = _winsize(master)
        assert after == (40, 100)
        assert (session.cols, session.rows) == (100, 40)
        session.close()
        _closed(master)
        held, slave = _occupy(master)
        reused = (held, slave)
        _apply(held, rows=11, cols=22)
        sentinel = _winsize(held)
        assert sentinel == (11, 22)
        with pytest.raises(PtyError, match="PTY is closed"):
            session.resize(cols=70, rows=30)
        assert (session.cols, session.rows) == (100, 40)
        assert _winsize(held) == sentinel
    finally:
        if reused is not None:
            _release(reused)
        await _stop(session)


def _apply(fd: int, *, rows: int, cols: int) -> None:
    geometry = struct.pack("HHHH", rows, cols, 0, 0)
    _ = fcntl.ioctl(fd, termios.TIOCSWINSZ, geometry)


def _winsize(fd: int) -> tuple[int, int]:
    raw = fcntl.ioctl(fd, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0))
    rows, cols, _xpixel, _ypixel = struct.unpack("HHHH", raw)
    return rows, cols


def _occupy(freed: int) -> _Pair:
    """Put a live PTY on the freed master number so a stale ioctl would show."""
    master, slave = pty.openpty()
    if master == freed:
        return master, slave
    if slave == freed:
        os.close(master)
        os.close(slave)
        raise AssertionError(f"slave reused freed master {freed}")
    _ = os.dup2(master, freed)
    os.close(master)
    return freed, slave


def _release(pair: _Pair) -> None:
    for fd in pair:
        try:
            os.close(fd)
        except OSError:
            pass


def _session(tmp_path: Path) -> PtySession:
    target = build_target("agent", tmp_path, runtime_mounts=(), allowed_programs=frozenset())
    spec = IsolatedPtyLaunch(
        _LocalLauncher(),
        target,
        tuple(_ARGV),
        asyncio.get_running_loop().time() + 5,
    )
    return PtySession(spec, _ignore)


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
