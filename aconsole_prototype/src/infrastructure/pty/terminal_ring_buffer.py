"""Keep the newest 2 MiB of terminal bytes.

``write`` appends a chunk and discards the oldest bytes once the tail
exceeds capacity. A chunk larger than the capacity contributes only its
own tail. ``snapshot`` returns the bytes currently retained.
"""

from __future__ import annotations

_CAPACITY = 2 * 1024 * 1024


class TerminalRingBuffer:
    """Fixed-capacity history of raw PTY output."""

    def __init__(self, capacity: int = _CAPACITY) -> None:
        self._capacity: int = capacity
        self._tail: bytearray = bytearray()

    def write(self, data: bytes) -> None:
        capacity = self._capacity
        tail = self._tail
        tail.extend(data[-capacity:])
        if len(tail) > capacity:
            tail = tail[-capacity:]
            self._tail = tail

    def snapshot(self) -> bytes:
        return bytes(self._tail)
