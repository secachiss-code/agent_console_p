"""Own one PTY session's process, handle, and output subscriptions."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.process_wait import terminate_and_reap

type Sink = Callable[[bytes], None]
type Factory = Callable[[Sink], PtySession]

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _PtyHandle:
    pty_id: UUID
    pid: int


PtyHandle = _PtyHandle


@dataclass(slots=True)
class _Entry:
    pty_id: UUID
    session: PtySession
    startup: asyncio.Task[PtyHandle] | None = None
    stopping: asyncio.Task[int] | None = None
    watcher: asyncio.Task[None] | None = None
    sinks: dict[UUID, Sink] = field(default_factory=dict)


class PtyManager:
    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}

    async def start(self, session_id: str, build: Factory) -> PtyHandle:
        entry = self._entries.get(session_id)
        if entry is None:
            pty_id = uuid4()

            def emit(chunk: bytes) -> None:
                current = self._entries.get(session_id)
                if current is not None and current.pty_id == pty_id:
                    self._deliver(current, chunk)

            slot = _Entry(pty_id, build(emit))
            self._entries[session_id] = slot
            slot.startup = asyncio.create_task(self._start(session_id, slot))
            entry = slot
        if entry.stopping is not None:
            raise RuntimeError("PTY is stopping")
        startup = entry.startup
        if startup is None:
            raise RuntimeError("PTY is unavailable")
        handle = await asyncio.shield(startup)
        if self._entries.get(session_id) is not entry or entry.stopping is not None:
            raise RuntimeError("PTY stopped during start")
        return handle

    async def _start(self, session_id: str, entry: _Entry) -> PtyHandle:
        try:
            pid = await entry.session.start()
        except BaseException:
            entry.session.close()
            if entry.stopping is None:
                self._forget(session_id, entry)
            raise
        entry.watcher = asyncio.create_task(self._watch(session_id, entry))
        return PtyHandle(entry.pty_id, pid)

    async def _watch(self, session_id: str, entry: _Entry) -> None:
        _ = await entry.session.wait_closed()
        if entry.stopping is None:
            self._forget(session_id, entry)

    def subscribe(self, session_id: str, pty_id: UUID, sink: Sink) -> UUID:
        entry = self._require_running(session_id, pty_id)
        subscription_id = uuid4()
        history = entry.session.ring.snapshot()
        if history:
            sink(history)
        entry.sinks[subscription_id] = sink
        return subscription_id

    def unsubscribe(self, session_id: str, subscription_id: UUID) -> None:
        entry = self._entries.get(session_id)
        if entry is not None:
            _ = entry.sinks.pop(subscription_id, None)

    def get_session(self, session_id: str, pty_id: UUID) -> PtySession:
        return self._require_running(session_id, pty_id).session

    def _require_running(self, session_id: str, pty_id: UUID) -> _Entry:
        entry = self._entries.get(session_id)
        if entry is None or entry.pty_id != pty_id or entry.stopping is not None:
            raise LookupError("PTY is unavailable")
        startup = entry.startup
        if startup is None or not startup.done() or entry.session.master_fd is None:
            raise LookupError("PTY is unavailable")
        return entry

    async def stop(self, session_id: str) -> int | None:
        entry = self._entries.get(session_id)
        if entry is None:
            return None
        stopping = entry.stopping
        if stopping is None or (
            stopping.done() and not stopping.cancelled() and stopping.exception() is not None
        ):
            stopping = asyncio.create_task(self._stop(session_id, entry))
            entry.stopping = stopping
        return await asyncio.shield(stopping)

    async def _stop(self, session_id: str, entry: _Entry) -> int:
        startup = entry.startup
        if startup is None:
            raise RuntimeError("The terminal was never started")
        try:
            _ = await asyncio.shield(startup)
        except Exception:
            self._forget(session_id, entry)
            raise
        child = entry.session.child
        if child is None:
            raise RuntimeError("The terminal has no process")
        entry.session.close()
        if child.returncode is None:
            await terminate_and_reap(child)
        code = await entry.session.wait_closed()
        if entry.watcher is not None:
            await entry.watcher
        self._forget(session_id, entry)
        return code

    def _forget(self, session_id: str, entry: _Entry) -> None:
        entry.sinks.clear()
        if self._entries.get(session_id) is entry:
            del self._entries[session_id]

    def _deliver(self, entry: _Entry, chunk: bytes) -> None:
        for subscription_id, sink in tuple(entry.sinks.items()):
            try:
                sink(chunk)
            except Exception:
                _ = entry.sinks.pop(subscription_id, None)
                _LOG.warning("PTY subscriber could not accept output")
