"""Semantic lines from a raw PTY byte stream.

The xterm path receives each chunk unchanged. The semantic path keeps a
UTF-8 decoder, an unfinished CSI sequence, and the current logical line.
A cut inside a UTF-8 character or a CSI sequence emits no StreamItem.
A line ends at ``\\n``. A ``\\r`` before that ``\\n`` is not text. CSI and a
one-byte Fe escape are removed. An empty visible line emits nothing.

``max_line`` counts visible characters. The open line and the unfinished
CSI are each capped by it. Overflow is ``OVERFLOW_DROP``: once the open
line grows past ``max_line``, its text is discarded and further characters
are ignored until the next newline. That newline emits one ``LIMIT_KIND``
item. The following line is parsed as usual.

``bounded_tail`` and ``boundary_kind`` are that rule. Later chunked
readers, including rollout lines, use them so a long line has one result.
"""

from __future__ import annotations

import codecs

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

OVERFLOW_DROP = "drop"
LINE_KIND = "line"
LIMIT_KIND = "line_limit"


def bounded_tail(size: int, *, max_line: int) -> tuple[int, bool]:
    """How much of an unfinished line to keep, and whether it is dropping.

    ``size`` is the pending length in the caller's unit (characters or
    bytes). Past ``max_line`` the tail is empty and the line is dropping
    until the next newline.
    """
    _positive(max_line)
    if size > max_line:
        return 0, True
    return size, False


def boundary_kind(line: str | bytes, *, max_line: int, dropping: bool) -> str:
    """Event kind at a newline, or ``""`` when the visible line is empty.

    A dropping line, or one longer than ``max_line``, yields ``LIMIT_KIND``
    once. The caller then starts the next line empty and not dropping.
    """
    _positive(max_line)
    if dropping or len(line) > max_line:
        return LIMIT_KIND
    if len(line) == 0:
        return ""
    return LINE_KIND


def _positive(max_line: int) -> None:
    if isinstance(max_line, bool) or max_line < 1:
        raise ValueError("max_line must be a positive integer")


class StreamNormalizer:
    """One tab's semantic stream beside the raw PTY bytes."""

    def __init__(self, tab_id: str, source: str, *, max_line: int) -> None:
        _positive(max_line)
        self._tab_id: str = tab_id
        self._source: str = source
        self._max_line: int = max_line
        self._decoder: codecs.IncrementalDecoder = codecs.getincrementaldecoder("utf-8")()
        self._esc: bool = False
        self._in_csi: bool = False
        self._csi: str = ""
        self._cr: bool = False
        self._chars: list[str] = []
        self._dropping: bool = False
        self._last: str = ""

    @property
    def retained(self) -> int:
        """Visible characters kept for the open line."""
        return len(self._chars)

    @property
    def pending_line(self) -> str:
        """Open line. Empty after ``OVERFLOW_DROP`` discards it."""
        return "".join(self._chars)

    @property
    def dropping(self) -> bool:
        return self._dropping

    @property
    def last_visible_line(self) -> str:
        return self._last

    def push(self, chunk: bytes) -> tuple[bytes, tuple[StreamItem, ...]]:
        """Return the original chunk and the lines this chunk completed."""
        text = self._decoder.decode(chunk, final=False)
        items: list[StreamItem] = []
        for char in text:
            item = self._one(char)
            if item is not None:
                items.append(item)
        return chunk, tuple(items)

    def _one(self, char: str) -> StreamItem | None:
        if self._in_csi:
            return self._csi_char(char)
        if self._esc:
            return self._after_esc(char)
        if self._cr:
            self._cr = False
            if char == "\n":
                return self._close()
        return self._plain(char)

    def _after_esc(self, char: str) -> StreamItem | None:
        self._esc = False
        if char == "[":
            self._in_csi = True
            self._csi = ""
            return None
        if 0x40 <= ord(char) <= 0x5F:
            return None
        return self._plain(char)

    def _csi_char(self, char: str) -> StreamItem | None:
        code = ord(char)
        if 0x20 <= code <= 0x3F:
            if len(self._csi) < self._max_line:
                self._csi += char
            return None
        self._in_csi = False
        self._csi = ""
        if 0x40 <= code <= 0x7E:
            return None
        return self._plain(char)

    def _plain(self, char: str) -> StreamItem | None:
        if char == "\r":
            self._cr = True
            return None
        if char == "\n":
            return self._close()
        if char == "\x1b":
            self._esc = True
            return None
        if self._dropping:
            return None
        _kept, dropping = bounded_tail(len(self._chars) + 1, max_line=self._max_line)
        if dropping:
            self._chars.clear()
            self._dropping = True
            return None
        self._chars.append(char)
        return None

    def _close(self) -> StreamItem | None:
        text = "".join(self._chars)
        dropping = self._dropping
        self._chars.clear()
        self._dropping = False
        kind = boundary_kind(text, max_line=self._max_line, dropping=dropping)
        if kind == LINE_KIND:
            self._last = text
            return self._make(LINE_KIND, {"text": text})
        if kind == LIMIT_KIND:
            return self._make(
                LIMIT_KIND,
                {"max_line": self._max_line, "reason": OVERFLOW_DROP},
            )
        return None

    def _make(self, kind: str, payload: dict[str, JsonValue]) -> StreamItem:
        return StreamItem(
            tab_id=self._tab_id,
            source=self._source,
            kind=kind,
            payload_json=JsonSerializer.dumps(payload),
        )
