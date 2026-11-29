"""Coalesce raw PTY output into P01 binary frames.

Each PTY owns one tail of at most 32 KiB. The first non-empty tail arms a
16 ms timer. A push that reaches 32 KiB takes the whole tail and emits it at
once, so a burst never waits behind a stale deadline. Full 32 KiB slices of a
larger push are emitted immediately too; only the remainder is timed.

``flush`` takes the buffer and clears the timer before calling the sink.
``close`` drops the tail, cancels its timer, and forgets the PTY. Both bump
the per-PTY generation, so a callback that was already queued cannot flush a
new tail of the same PTY. Timers are keyed by PTY and carry the entry they
belong to, so another PTY's deadline never touches this tail.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from contracts.pty_frame import MAX_PAYLOAD_BYTES, PtyFrame, PtyFrameKind, encode_pty_frame

FLUSH_DELAY_S = 0.016
MAX_FRAME_BYTES = MAX_PAYLOAD_BYTES

type FrameSink = Callable[[bytes], None]


class TimerHandle(Protocol):
    """Cancel one scheduled callback. Cancelling twice is harmless."""

    def cancel(self) -> None: ...


class Clock(Protocol):
    """Schedule a one-shot callback after ``delay_s`` seconds."""

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> TimerHandle: ...


class _LoopClock:
    def call_later(self, delay_s: float, callback: Callable[[], None]) -> TimerHandle:
        return asyncio.get_running_loop().call_later(delay_s, callback)


@dataclass(slots=True)
class _Pending:
    data: bytearray = field(default_factory=bytearray)
    handle: TimerHandle | None = None
    generation: int = 0


class PtyCoalescer:
    """Turn one PTY's byte stream into ordered OUTPUT frames of at most 32 KiB."""

    def __init__(self, sink: FrameSink, clock: Clock | None = None) -> None:
        self._sink: FrameSink = sink
        self._clock: Clock = clock if clock is not None else _LoopClock()
        self._pending: dict[UUID, _Pending] = {}

    def push(self, pty_id: UUID, chunk: bytes) -> None:
        """Add ``chunk`` and emit every full 32 KiB frame without waiting."""
        if not chunk:
            return
        entry = self._pending.get(pty_id)
        if entry is None:
            entry = _Pending()
            self._pending[pty_id] = entry

        at = 0
        size = len(chunk)
        while at < size:
            room = MAX_FRAME_BYTES - len(entry.data)
            take = min(room, size - at)
            entry.data.extend(chunk[at : at + take])
            at += take
            if len(entry.data) == MAX_FRAME_BYTES:
                self._emit_taken(pty_id, entry)
        if entry.data:
            self._arm(pty_id, entry)

    def flush(self, pty_id: UUID) -> None:
        """Emit the current tail now, or do nothing when there is no tail."""
        entry = self._pending.get(pty_id)
        if entry is None:
            return
        self._emit_taken(pty_id, entry)

    def close(self, pty_id: UUID) -> None:
        """Drop the tail, invalidate its timer, and forget the PTY."""
        entry = self._pending.pop(pty_id, None)
        if entry is None:
            return
        handle = entry.handle
        entry.handle = None
        entry.generation += 1
        if handle is not None:
            handle.cancel()
        entry.data.clear()

    def _arm(self, pty_id: UUID, entry: _Pending) -> None:
        if entry.handle is not None:
            return
        generation = entry.generation

        def expire() -> None:
            self._expire(pty_id, entry, generation)

        entry.handle = self._clock.call_later(FLUSH_DELAY_S, expire)

    def _expire(self, pty_id: UUID, entry: _Pending, generation: int) -> None:
        if self._pending.get(pty_id) is not entry or entry.generation != generation:
            return
        self.flush(pty_id)

    def _emit_taken(self, pty_id: UUID, entry: _Pending) -> None:
        """Detach the tail and its timer before handing bytes to the sink."""
        handle = entry.handle
        entry.handle = None
        entry.generation += 1
        if handle is not None:
            handle.cancel()
        data = bytes(entry.data)
        entry.data.clear()
        for start in range(0, len(data), MAX_FRAME_BYTES):
            payload = data[start : start + MAX_FRAME_BYTES]
            self._sink(encode_pty_frame(PtyFrame(PtyFrameKind.OUTPUT, pty_id, payload)))
