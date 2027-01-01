"""Read a persistent JSON-lines provider subprocess."""

from __future__ import annotations

import asyncio
import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable
from typing import override

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_provider import DialogProvider
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import obj

# Colour and cursor sequences of CLI logs: the reason is shown as plain text.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


class PipeDialog(DialogProvider, ABC):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.child: asyncio.subprocess.Process | None = None
        self.reader: asyncio.Task[None] | None = None
        self.stderr: asyncio.Task[None] | None = None
        self.stderr_tail: bytes = b""
        self.tasks: set[asyncio.Task[None]] = set()
        self.closing: bool = False

    async def open(self, args: tuple[str, ...]) -> None:
        self.child = await asyncio.create_subprocess_exec(
            *self.command,
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,
        )
        self.stderr = asyncio.create_task(self.read_stderr())
        self.reader = asyncio.create_task(self.read())

    @override
    def alive(self) -> bool:
        return self.reader is not None and not self.reader.done()

    async def read_stderr(self) -> None:
        if self.child is None or self.child.stderr is None:
            raise OSError("CLI is unavailable")
        while chunk := await self.child.stderr.read(4096):
            self.stderr_tail = (self.stderr_tail + chunk)[-4096:]

    async def write(self, payload: dict[str, JsonValue]) -> None:
        if self.child is None or self.child.stdin is None:
            raise OSError("CLI is unavailable")
        self.child.stdin.write(msgspec.json.encode(payload) + b"\n")
        await self.child.stdin.drain()

    def background(self, work: Awaitable[None]) -> None:
        async def run() -> None:
            try:
                await work
            except (OSError, ValueError, TimeoutError) as error:
                self.state.error = str(error)[:1000]
                self.state.save()

        task = asyncio.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def read(self) -> None:
        if self.child is None or self.child.stdout is None:
            raise OSError("CLI is unavailable")
        try:
            while line := await self.child.stdout.readline():
                try:
                    event = obj(JsonSerializer.loads(line.decode()))
                except AconsoleError:
                    continue
                await self.event(event)
        except (ValueError, OSError) as error:
            self.state.error = str(error)[:1000]
        finally:
            self.state.ready = False
            if self.stderr is not None and self.child.returncode is not None:
                await self.stderr
            # A CLI stopped by AConsole is no error, whatever it logged on the way out.
            if self.closing:
                self.finish(self.state.error)
            else:
                reason = _ANSI.sub("", self.stderr_tail.decode(errors="replace")).strip()
                self.finish(self.state.error or reason[-1000:] or "CLI connection closed")

    @abstractmethod
    async def event(self, event: dict[str, JsonValue]) -> None: ...

    @override
    async def close(self) -> None:
        self.closing = True
        await super().close()
        for task in self.tasks:
            _ = task.cancel()
        if self.reader is not None:
            _ = self.reader.cancel()
        if self.stderr is not None:
            _ = self.stderr.cancel()
        if self.child is not None and self.child.returncode is None:
            self.child.terminate()
            try:
                _ = await asyncio.wait_for(self.child.wait(), 2)
            except TimeoutError:
                self.child.kill()
                _ = await self.child.wait()
