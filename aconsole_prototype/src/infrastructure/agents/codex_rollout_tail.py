"""Completed lines from a Codex rollout file.

One reader tracks a single source: its device and inode, how many bytes
have been consumed, and the unfinished tail after the last LF. That
tail is already included in the cursor. ``read`` yields the non-empty
lines completed by the new bytes. The tail stays
until a later read sees its LF. The same file with no new bytes yields
an empty batch and does not move the cursor.

A different file, or the same file grown shorter than the cursor, drops
the previous tail and reads from the start. A cursor that restarts is a
new generation: the new offsets are not a continuation of the old ones.

Zstandard frames are decoded before the line split. The cursor and
``max_line`` both count decompressed bytes. ``max_line`` is chosen by
the caller. The card requires a bounded line and does not fix the number.

Once an open line passes ``max_line``, further bytes of that line are
not kept. The next LF yields one line-limit diagnostic, then parsing
resumes. Quota fields and StreamItem conversion belong to the Codex adapter.
"""

from __future__ import annotations

from compression import zstd
from dataclasses import dataclass
from pathlib import Path

from infrastructure.pty.stream_normalizer import (
    LIMIT_KIND,
    LINE_KIND,
    OVERFLOW_DROP,
    boundary_kind,
    bounded_tail,
)

_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def take_complete_lines(pending: bytes, chunk: bytes) -> tuple[list[bytes], bytes]:
    """Split on LF. Empty pieces are dropped. The unfinished suffix is the tail."""
    *complete, tail = (pending + chunk).split(b"\n")
    return [line for line in complete if line], tail


@dataclass(frozen=True, slots=True, kw_only=True)
class _LineLimit:
    """The open line passed ``max_line`` and was dropped until the next LF."""

    kind: str
    max_line: int
    reason: str


LineLimit = _LineLimit


def _limit(max_line: int) -> LineLimit:
    return _LineLimit(kind=LIMIT_KIND, max_line=max_line, reason=OVERFLOW_DROP)


class CodexRolloutTail:
    """Tail one rollout file and yield only the lines it has finished."""

    def __init__(self, *, max_line: int) -> None:
        _ = bounded_tail(0, max_line=max_line)
        self._max_line: int = max_line
        self._source_id: str | None = None
        self._position: int = 0
        self._raw_pos: int = 0
        self._tail: bytearray = bytearray()
        self._dropping: bool = False
        self._zstd: bool | None = None
        self._decoder: zstd.ZstdDecompressor | None = None

    @property
    def source_id(self) -> str | None:
        """Device and inode of the file the cursor currently follows."""
        return self._source_id

    @property
    def position(self) -> int:
        """Bytes consumed. Decompressed bytes when the source is Zstandard."""
        return self._position

    @property
    def tail(self) -> bytes:
        """Unfinished line. Empty while an overlong line is being dropped."""
        return bytes(self._tail)

    def read(self, path: Path) -> tuple[bytes | LineLimit, ...]:
        """Return lines completed by the new bytes of ``path``.

        No new bytes leaves the cursor and the tail unchanged.
        """
        info = path.stat()
        source_id = f"{info.st_dev}:{info.st_ino}"
        if source_id != self._source_id or info.st_size < self._raw_pos:
            self._reset(source_id)
        if info.st_size == self._raw_pos:
            return ()
        with path.open("rb") as handle:
            _ = handle.seek(self._raw_pos)
            raw = handle.read()
        if not raw:
            return ()
        if self._zstd is None:
            self._zstd = raw.startswith(_ZSTD_MAGIC)
        if self._zstd:
            return self._read_zstd(raw)
        self._raw_pos += len(raw)
        self._position += len(raw)
        return self._lines(raw)

    def _reset(self, source_id: str) -> None:
        self._source_id = source_id
        self._position = 0
        self._raw_pos = 0
        self._tail.clear()
        self._dropping = False
        self._zstd = None
        self._decoder = None

    def _read_zstd(self, raw: bytes) -> tuple[bytes | LineLimit, ...]:
        found: list[bytes | LineLimit] = []
        pending = raw
        window = self._max_line + 1
        while True:
            decoder = self._decoder
            if decoder is None or decoder.eof:
                decoder = zstd.ZstdDecompressor()
                self._decoder = decoder
            part = _as_bytes(decoder.decompress(pending, max_length=window))
            pending = b""
            if part:
                self._position += len(part)
                found.extend(self._lines(part))
            unused = _as_bytes(decoder.unused_data)
            if unused:
                self._decoder = zstd.ZstdDecompressor()
                pending = unused
                continue
            if decoder.needs_input:
                break
            if decoder.eof:
                self._decoder = None
                break
        self._raw_pos += len(raw)
        return tuple(found)

    def _lines(self, chunk: bytes) -> tuple[bytes | LineLimit, ...]:
        found: list[bytes | LineLimit] = []
        start = 0
        limit = self._max_line
        while start < len(chunk):
            if self._dropping:
                newline = chunk.find(b"\n", start)
                if newline < 0:
                    break
                self._close_limit(found)
                start = newline + 1
                continue
            newline = chunk.find(b"\n", start)
            end = len(chunk) if newline < 0 else newline
            piece = chunk[start:end]
            _kept, dropping = bounded_tail(len(self._tail) + len(piece), max_line=limit)
            if dropping:
                self._tail.clear()
                self._dropping = True
                if newline < 0:
                    break
                self._close_limit(found)
                start = newline + 1
                continue
            if newline < 0:
                self._tail.extend(piece)
                break
            complete, tail = take_complete_lines(bytes(self._tail), chunk[start : newline + 1])
            self._tail = bytearray(tail)
            for line in complete:
                kind = boundary_kind(line, max_line=limit, dropping=False)
                if kind == LINE_KIND:
                    found.append(line)
                elif kind == LIMIT_KIND:
                    found.append(_limit(limit))
            start = newline + 1
        return tuple(found)

    def _close_limit(self, found: list[bytes | LineLimit]) -> None:
        self._dropping = False
        self._tail.clear()
        if boundary_kind(b"", max_line=self._max_line, dropping=True) == LIMIT_KIND:
            found.append(_limit(self._max_line))


def _as_bytes(value: object) -> bytes:
    if isinstance(value, bytes):
        return value
    raise RuntimeError("zstd returned no byte string")
