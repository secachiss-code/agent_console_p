"""P07: coalesce PTY output by the 32 KiB limit or the 16 ms deadline."""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

from contracts.pty_frame import PtyFrame, PtyFrameKind, decode_pty_frame
from presentation.transport.pty_coalescer import PtyCoalescer

_PTY_A = UUID("00112233-4455-6677-8899-aabbccddeeff")
_PTY_B = UUID("ffeeddcc-bbaa-9988-7766-554433221100")


def test_full_chunk_is_immediate_and_the_tail_waits_for_the_deadline() -> None:
    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)
    first = bytes(range(256)) * 128
    assert len(first) == 32768

    coalescer.push(_PTY_A, first)
    assert _payloads_for(frames, _PTY_A) == [first]

    coalescer.push(_PTY_A, b"z")
    clock.advance_us(15_999)
    assert _payloads_for(frames, _PTY_A) == [first]

    clock.advance_us(1)
    assert _payloads_for(frames, _PTY_A) == [first, b"z"]
    clock.advance_us(1_000)
    assert len(frames) == 2


def test_large_push_emits_ordered_32k_frames_and_times_only_the_remainder() -> None:
    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)
    data = bytes((index * 37 + 11) % 256 for index in range(65537))

    coalescer.push(_PTY_A, data)
    assert [len(payload) for payload in _payloads_for(frames, _PTY_A)] == [32768, 32768]
    assert b"".join(_payloads_for(frames, _PTY_A)) == data[:65536]

    clock.advance_us(15_999)
    assert len(frames) == 2

    clock.advance_us(1)
    payloads = _payloads_for(frames, _PTY_A)
    assert [len(payload) for payload in payloads] == [32768, 32768, 1]
    assert payloads[2] == data[65536:]

    clock.advance_us(1_000)
    assert len(frames) == 3


def test_boundaries_32767_32768_and_32769() -> None:
    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)

    coalescer.push(_PTY_A, b"a" * 32767)
    assert frames == []
    clock.advance_us(15_999)
    assert frames == []
    clock.advance_us(1)
    assert _payloads_for(frames, _PTY_A) == [b"a" * 32767]

    coalescer.push(_PTY_A, b"b" * 32768)
    assert _payloads_for(frames, _PTY_A)[-1] == b"b" * 32768
    assert len(frames) == 2

    coalescer.push(_PTY_A, b"c" * 32769)
    assert len(_payloads_for(frames, _PTY_A)) == 3
    clock.advance_us(15_999)
    assert len(frames) == 3
    clock.advance_us(1)
    payloads = _payloads_for(frames, _PTY_A)
    assert [len(payload) for payload in payloads] == [32767, 32768, 32768, 1]


def test_another_ptys_timer_does_not_flush_this_tail() -> None:
    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)

    coalescer.push(_PTY_A, b"a")
    coalescer.push(_PTY_B, b"b")
    assert len(clock.handles) == 2
    timer_a, timer_b = clock.handles

    clock.fire(timer_b)
    assert _payloads_for(frames, _PTY_B) == [b"b"]
    assert _payloads_for(frames, _PTY_A) == []

    clock.advance_us(15_999)
    assert _payloads_for(frames, _PTY_A) == []
    clock.advance_us(1)
    assert _payloads_for(frames, _PTY_A) == [b"a"]
    assert timer_a.deadline_us == 16_000


def test_cancelled_timer_cannot_emit_a_duplicate_or_a_new_tail() -> None:
    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)

    coalescer.push(_PTY_A, b"o")
    stale = clock.handles[0]

    coalescer.push(_PTY_A, b"x" * 32768)
    assert [len(payload) for payload in _payloads_for(frames, _PTY_A)] == [32768]
    clock.advance_us(15_999)
    assert len(frames) == 1

    clock.fire(stale)
    assert len(frames) == 1

    clock.advance_us(1)
    payloads = _payloads_for(frames, _PTY_A)
    assert [len(payload) for payload in payloads] == [32768, 1]
    assert payloads[0] == b"o" + b"x" * 32767
    assert payloads[1] == b"x"


def test_flush_invalidates_the_timer_and_close_invalidates_a_queued_callback() -> None:
    clock = _FakeClock()
    frames: list[bytes] = []
    coalescer = PtyCoalescer(frames.append, clock)

    coalescer.push(_PTY_A, b"first")
    stale = clock.handles[0]
    coalescer.flush(_PTY_A)
    assert _payloads_for(frames, _PTY_A) == [b"first"]

    coalescer.push(_PTY_A, b"second")
    clock.fire(stale)
    assert _payloads_for(frames, _PTY_A) == [b"first"]
    clock.advance_us(16_000)
    assert _payloads_for(frames, _PTY_A) == [b"first", b"second"]

    coalescer.push(_PTY_A, b"dropped")
    closed_timer = clock.handles[-1]
    coalescer.close(_PTY_A)
    assert _payloads_for(frames, _PTY_A) == [b"first", b"second"]

    coalescer.push(_PTY_A, b"next")
    clock.fire(closed_timer)
    assert _payloads_for(frames, _PTY_A) == [b"first", b"second"]
    clock.advance_us(15_999)
    assert _payloads_for(frames, _PTY_A) == [b"first", b"second"]
    clock.advance_us(1)
    assert _payloads_for(frames, _PTY_A) == [b"first", b"second", b"next"]
    clock.advance_us(1_000)
    assert len(frames) == 3


def _payloads_for(frames: list[bytes], pty_id: UUID) -> list[bytes]:
    return [frame.payload for frame in _decoded(frames) if frame.pty_id == pty_id]


def _decoded(frames: list[bytes]) -> list[PtyFrame]:
    return [decode_pty_frame(raw, expected=PtyFrameKind.OUTPUT) for raw in frames]


class _FakeTimer:
    def __init__(self, deadline_us: int, order: int, callback: Callable[[], None]) -> None:
        self.deadline_us: int = deadline_us
        self.order: int = order
        self.callback: Callable[[], None] = callback
        self.cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeClock:
    def __init__(self) -> None:
        self.now_us: int = 0
        self.handles: list[_FakeTimer] = []

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> _FakeTimer:
        timer = _FakeTimer(self.now_us + round(delay_s * 1_000_000), len(self.handles), callback)
        self.handles.append(timer)
        return timer

    def advance_us(self, micros: int) -> None:
        target = self.now_us + micros
        while True:
            due = [
                timer
                for timer in self.handles
                if not timer.cancelled and timer.deadline_us <= target
            ]
            if not due:
                break
            timer = min(due, key=lambda item: (item.deadline_us, item.order))
            self.handles.remove(timer)
            self.now_us = timer.deadline_us
            timer.callback()
        self.now_us = target

    def fire(self, timer: _FakeTimer) -> None:
        if timer in self.handles:
            self.handles.remove(timer)
        timer.callback()
