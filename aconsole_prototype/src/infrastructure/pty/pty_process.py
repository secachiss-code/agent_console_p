from __future__ import annotations

import asyncio
import errno
import os
import pty
from collections.abc import Buffer, Callable
from typing import Protocol

from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_error import PtyError
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.terminal_ring_buffer import TerminalRingBuffer
from infrastructure.runtime.isolated_launcher import ChildStdio

_CHUNK = 65536
_AGAIN = {errno.EAGAIN, errno.EWOULDBLOCK}


class _Reader(Protocol):
    @property
    def master_fd(self) -> int | None: ...

    ring: TerminalRingBuffer
    on_output: Callable[[bytes], None]

    def close(self) -> None: ...


async def open_master(
    spec: IsolatedPtyLaunch | LocalPtyLaunch, *,
    open_pair: Callable[[], tuple[int, int]] | None = None,
) -> tuple[int, asyncio.subprocess.Process]:
    if isinstance(spec, IsolatedPtyLaunch) and spec.target.kind != "agent":
        raise PtyError("PTY requires an agent target")
    opener = pty.openpty if open_pair is None else open_pair
    master, slave = opener()
    try:
        os.set_blocking(master, False)
        if isinstance(spec, LocalPtyLaunch):
            process = await spec.launch(slave)
        else:
            process = await spec.launcher.launch(
                spec.target, spec.argv,
                stdio=ChildStdio(slave, slave, slave), deadline=spec.deadline,
            )
    except BaseException:
        close_fd(master)
        raise
    finally:
        close_fd(slave)
    return master, process


def read_master(session: _Reader) -> None:
    """Credit one readable burst, or close the session on EOF or EIO."""
    fd = session.master_fd
    if fd is None:
        return
    while session.master_fd == fd:
        try:
            chunk = os.read(fd, _CHUNK)
        except BlockingIOError:
            return
        except InterruptedError:
            continue
        except OSError as err:
            session.close()
            if err.errno == errno.EIO:
                return
            raise
        if not chunk:
            session.close()
            return
        session.ring.write(chunk)
        session.on_output(chunk)


def transmit(
    write: Callable[[int, Buffer], int],
    fd: int,
    pending: bytearray,
    at: int,
) -> int:
    """Return bytes consumed. ``0`` retries. A negative count waits."""
    view = memoryview(pending)[at:]
    try:
        try:
            written = write(fd, view)
        finally:
            view.release()
    except InterruptedError:
        return 0
    except OSError as err:
        if isinstance(err, BlockingIOError) or err.errno in _AGAIN:
            return -1
        raise
    if written <= 0:
        return -1
    room = len(pending) - at
    return room if written > room else written


def detach_master(fd: int) -> None:
    """Remove master read and write callbacks. A missing loop is ignored."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _ = loop.remove_reader(fd)
    _ = loop.remove_writer(fd)


def close_fd(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass
