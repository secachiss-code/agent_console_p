"""Read and write one non-blocking PTY master.

The 64 KiB queue advances only by ``os.write``. Resize packs rows, then cols.
"""

from __future__ import annotations

import asyncio
import fcntl
import os
import struct
import termios
from collections.abc import Buffer, Callable

from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_error import PtyError
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_process import (
    close_fd,
    detach_master,
    open_master,
    read_master,
    transmit,
)
from infrastructure.pty.terminal_ring_buffer import TerminalRingBuffer
from infrastructure.runtime.process_wait import terminate_and_reap

_INPUT_LIMIT = 65536


class PtySession:
    def __init__(
        self,
        launch: IsolatedPtyLaunch | LocalPtyLaunch,
        on_output: Callable[[bytes], None],
        *,
        input_limit: int = _INPUT_LIMIT,
    ) -> None:
        self.on_output: Callable[[bytes], None] = on_output
        self._input_limit: int = input_limit
        self._spec: IsolatedPtyLaunch | LocalPtyLaunch = launch
        self._starting: bool = False
        self.ring: TerminalRingBuffer = TerminalRingBuffer()
        self._master_fd: int | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._done: asyncio.Event | None = None
        self._released: bool = False
        self._pending: bytearray = bytearray()
        self._pending_at: int = 0
        self._writing: bool = False
        self._write: Callable[[int, Buffer], int] = _os_write
        self._cols: int | None = None
        self._rows: int | None = None

    @property
    def master_fd(self) -> int | None:
        return self._master_fd

    @property
    def child(self) -> asyncio.subprocess.Process | None:
        return self._proc

    @property
    def cols(self) -> int | None:
        return self._cols

    @property
    def rows(self) -> int | None:
        return self._rows

    async def start(
        self,
        *,
        open_pair: Callable[[], tuple[int, int]] | None = None,
        write: Callable[[int, Buffer], int] | None = None,
    ) -> int:
        if self._proc is not None or self._released or self._starting:
            raise RuntimeError("PTY session was already started")
        if write is not None:
            self._write = write
        self._starting = True
        try:
            master_fd, proc = await open_master(self._spec, open_pair=open_pair)
        finally:
            self._starting = False
        if self._released:
            close_fd(master_fd)
            await terminate_and_reap(proc)
            raise PtyError("PTY stopped during launch")
        self._master_fd = master_fd
        self._proc = proc
        self._done = asyncio.Event()
        try:
            asyncio.get_running_loop().add_reader(master_fd, self._on_readable)
        except BaseException:
            self.close()
            await terminate_and_reap(proc)
            raise
        return proc.pid

    async def wait_closed(self) -> int:
        done, proc = self._done, self._proc
        if done is None or proc is None:
            raise RuntimeError("PTY session is not reading")
        _ = await done.wait()
        return await proc.wait()

    def write_input(self, data: bytes) -> None:
        """Queue ``data``. A chunk that does not fit is refused intact."""
        if self._master_fd is None or self._released:
            raise PtyError("PTY is closed")
        if not data:
            return
        queued = len(self._pending) - self._pending_at
        if queued + len(data) > self._input_limit:
            raise PtyError("PTY input queue is full")
        self._pending.extend(data)
        self._drain()

    def resize(self, cols: int, rows: int) -> None:
        master_fd = self._master_fd
        if master_fd is None or self._released:
            raise PtyError("PTY is closed")
        geometry = struct.pack("HHHH", rows, cols, 0, 0)
        _ = fcntl.ioctl(master_fd, termios.TIOCSWINSZ, geometry)
        self._cols, self._rows = cols, rows

    def close(self) -> None:
        if self._released:
            return
        self._released = True
        fd = self._master_fd
        self._master_fd = None
        self._pending.clear()
        self._pending_at = 0
        self._writing = False
        if fd is not None:
            detach_master(fd)
            close_fd(fd)
        done = self._done
        if done is not None and not done.is_set():
            done.set()

    def _on_readable(self) -> None:
        read_master(self)

    def _on_writable(self) -> None:
        try:
            self._drain()
        except PtyError:
            return

    def _drain(self) -> None:
        fd = self._master_fd
        if fd is None or self._released:
            raise PtyError("PTY is closed")
        pending = self._pending
        at = self._pending_at
        while at < len(pending):
            try:
                written = transmit(self._write, fd, pending, at)
            except OSError as err:
                self.close()
                raise PtyError("PTY is closed") from err
            if written < 0:
                if at:
                    del pending[:at]
                self._pending_at = 0
                self._arm(fd)
                return
            at += written
            self._pending_at = at
        pending.clear()
        self._pending_at = 0
        self._disarm(fd)

    def _arm(self, fd: int) -> None:
        if self._writing or self._released or self._master_fd != fd:
            return
        asyncio.get_running_loop().add_writer(fd, self._on_writable)
        self._writing = True

    def _disarm(self, fd: int) -> None:
        if not self._writing:
            return
        self._writing = False
        try:
            _ = asyncio.get_running_loop().remove_writer(fd)
        except RuntimeError:
            return


def _os_write(master_fd: int, pending_view: Buffer) -> int:
    written = os.write(master_fd, pending_view)
    return written
