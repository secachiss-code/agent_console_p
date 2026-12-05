"""One Cursor terminal event and the state shared between events.

Cursor has no structured event stream. A raw PTY chunk is decoded by P08's
:class:`StreamNormalizer`; already-clean visible lines are accepted as well.
The state keeps the semantic normalizer, the last visible lines, the projected
status, and the number of real turns. An approval answer is recorded as an
echo, not as a new turn.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import final

from infrastructure.pty.stream_normalizer import StreamNormalizer

SOURCE = "cursor"
WORKING = "working"
WAITING_APPROVAL = "waiting_approval"
IDLE = "idle"
ERROR = "error"
DEFAULT_MAX_LINE = 8192
_SCREEN_LINES = 12


@dataclass(slots=True)
class CursorState:
    """Mutable stream state for one Cursor tab."""

    status: str | None = None
    turns: int = 0
    screen: list[str] = field(default_factory=list)
    pending_input: str = ""
    expected_echo: str | None = None
    _tab_id: str = ""
    _normalizer: StreamNormalizer | None = field(default=None, repr=False)

    def normalizer_for(self, tab_id: str, *, max_line: int = DEFAULT_MAX_LINE) -> StreamNormalizer:
        """Return the P08 normalizer bound to ``tab_id``."""
        if self._normalizer is None:
            self._tab_id = tab_id
            self._normalizer = StreamNormalizer(tab_id, SOURCE, max_line=max_line)
        elif self._tab_id != tab_id:
            raise ValueError("CursorState belongs to another tab")
        return self._normalizer

    @property
    def normalizer(self) -> StreamNormalizer | None:
        """The normalizer after the first event, if any."""
        return self._normalizer

    @property
    def last_visible_line(self) -> str:
        """The last non-empty semantic line seen on this tab."""
        if self.screen:
            return self.screen[-1]
        if self._normalizer is None:
            return ""
        return self._normalizer.last_visible_line

    def remember(self, line: str) -> None:
        """Keep a bounded tail of visible lines for the status projection."""
        self.screen.append(line)
        if len(self.screen) > _SCREEN_LINES:
            del self.screen[:-_SCREEN_LINES]

    def mark_status(self, status: str) -> bool:
        """Update the status and report whether it actually changed."""
        if self.status == status:
            return False
        self.status = status
        return True


@final
@dataclass(frozen=True, slots=True, init=False)
class CursorEvent:
    """A finished Cursor terminal input, already separated from the PTY.

    ``chunks``/``screen_chunks`` hold raw recorded output, including escape
    sequences and cuts. ``line``/``text`` hold an already cleaned visible line.
    ``input`` is the user's terminal input; a partial answer without a newline
    does not submit anything. A shared ``state`` keeps split sequences intact.
    """

    chunks: tuple[bytes | str, ...]
    lines: tuple[str, ...]
    input: bytes | str | None
    state: CursorState | None

    def __init__(
        self,
        chunk: bytes | str | None = None,
        *,
        chunks: tuple[bytes | str, ...] | list[bytes | str] | None = None,
        screen_chunks: tuple[bytes | str, ...] | list[bytes | str] | None = None,
        raw: bytes | str | None = None,
        line: bytes | str | None = None,
        text: str | None = None,
        input: bytes | str | None = None,
        state: CursorState | None = None,
    ) -> None:
        raw_chunks: list[bytes | str] = []
        for group in (chunks, screen_chunks):
            if group is not None:
                raw_chunks.extend(group)
        for item in (chunk, raw):
            if item is not None:
                raw_chunks.append(item)
        lines: list[str] = []
        for item in (line, text):
            if item is None:
                continue
            value = item.decode("utf-8", errors="replace") if isinstance(item, bytes) else item
            lines.extend(value.splitlines() or [value])
        object.__setattr__(self, "chunks", tuple(raw_chunks))
        object.__setattr__(self, "lines", tuple(lines))
        object.__setattr__(self, "input", input)
        object.__setattr__(self, "state", state)

    @property
    def chunk(self) -> bytes | str | None:
        """The first raw chunk, if the caller supplied exactly one."""
        return self.chunks[0] if self.chunks else None

    @property
    def raw(self) -> tuple[bytes | str, ...]:
        """All raw chunks in arrival order."""
        return self.chunks

    @property
    def screen_chunks(self) -> tuple[bytes | str, ...]:
        """Alias for the recorded raw chunks."""
        return self.chunks

    @property
    def line(self) -> str | None:
        """The first already-clean visible line."""
        return self.lines[0] if self.lines else None

    @property
    def text(self) -> str | None:
        """All already-clean visible lines joined for a screen probe."""
        return "\n".join(self.lines) if self.lines else None


__all__ = [
    "CursorEvent",
    "CursorState",
    "DEFAULT_MAX_LINE",
    "ERROR",
    "IDLE",
    "SOURCE",
    "WAITING_APPROVAL",
    "WORKING",
]
