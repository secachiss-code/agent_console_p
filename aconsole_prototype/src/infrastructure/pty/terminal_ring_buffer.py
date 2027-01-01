"""Keep the newest 2 MiB of terminal bytes.

``write`` appends a chunk and drops whole old chunks, cutting only the oldest
one that is left. So a full buffer costs as much as the chunk, not a copy of
everything kept. ``snapshot`` joins the bytes currently retained.
"""

from __future__ import annotations

from collections import deque

_CAPACITY = 2 * 1024 * 1024
_JOIN = 4096  # small chunks are joined, so that one byte does not cost a whole object


class TerminalRingBuffer:
    """Fixed-capacity history of raw PTY output."""

    def __init__(self, capacity: int = _CAPACITY) -> None:
        self._capacity: int = capacity
        self._size: int = 0
        self._chunks: deque[bytes] = deque()

    def write(self, data: bytes) -> None:
        chunk = bytes(data[-self._capacity:]) if self._capacity else b""
        if not chunk:
            return
        chunks = self._chunks
        self._size += len(chunk)
        if chunks and len(chunks[-1]) + len(chunk) <= _JOIN:
            chunk = chunks.pop() + chunk
        chunks.append(chunk)
        while self._size > self._capacity:
            oldest = chunks.popleft()
            extra = self._size - self._capacity
            if len(oldest) > extra:
                chunks.appendleft(oldest[extra:])
                self._size = self._capacity
            else:
                self._size -= len(oldest)

    def snapshot(self) -> bytes:
        return b"".join(self._chunks)
