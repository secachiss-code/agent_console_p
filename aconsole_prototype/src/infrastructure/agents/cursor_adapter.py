"""Project Cursor terminal events and capabilities onto typed items.

Cursor is the honest fallback agent: it has no hook, statusline, or structured
approval protocol. The raw PTY bytes stay on the xterm path; this adapter only
projects P08's cleaned visible lines and the status read from them. The native
terminal question is never answered automatically, so ``auto-allow`` and every
other mode that needs an absent protocol is refused by :func:`capabilities`
before a profile can start.
"""

from __future__ import annotations

from typing import final

from contracts.stream_dto import StreamItem
from infrastructure.agents.cursor_capabilities_dto import (
    AUTO_ALLOW,
    CURSOR_CAPABILITIES,
    CURSOR_SOURCE,
    NATIVE,
    NATIVE_PERMISSION,
    AgentCapabilities,
)
from infrastructure.agents.cursor_event_dto import (
    DEFAULT_MAX_LINE,
    ERROR,
    IDLE,
    SOURCE,
    WAITING_APPROVAL,
    WORKING,
    CursorEvent,
    CursorState,
)
from infrastructure.agents.cursor_screen import (
    STATUS_KIND,
    apply_line,
    line_text,
    observe_input,
    status_item,
)
from infrastructure.pty.stream_normalizer import LINE_KIND


def capabilities() -> AgentCapabilities:
    """Return only the native approval capability Cursor can really offer."""
    return CURSOR_CAPABILITIES.with_permissions(native_only=True)


def normalize_cursor(tab_id: str, event: CursorEvent) -> tuple[StreamItem, ...]:
    """Convert one recorded Cursor event into items bound to ``tab_id``."""
    _require_tab(tab_id)
    state = CursorState() if event.state is None else event.state
    return _normalize(tab_id, event, state, DEFAULT_MAX_LINE)


@final
class CursorStreamAdapter:
    """Normalize Cursor chunks and keep one state per tab between events."""

    def __init__(
        self,
        tab_id: str | None = None,
        *,
        max_line: int = DEFAULT_MAX_LINE,
        state: CursorState | None = None,
    ) -> None:
        self._tab_id: str | None = tab_id
        self._max_line: int = max_line
        self._state: CursorState = CursorState() if state is None else state

    @property
    def state(self) -> CursorState:
        return self._state

    @property
    def status(self) -> str | None:
        return self._state.status

    @property
    def turns(self) -> int:
        return self._state.turns

    @property
    def last_visible_line(self) -> str:
        return self._state.last_visible_line

    @property
    def screen(self) -> tuple[str, ...]:
        return tuple(self._state.screen)

    def feed(self, tab_id: str, event: CursorEvent) -> tuple[StreamItem, ...]:
        """Return items for one event bound to the verified tab."""
        _require_tab(tab_id)
        state = self._state if event.state is None else event.state
        return _normalize(tab_id, event, state, self._max_line)

    def push(self, event: CursorEvent) -> tuple[StreamItem, ...]:
        """Return items using the tab passed to the constructor."""
        if self._tab_id is None:
            raise ValueError("tab_id is required for push")
        return self.feed(self._tab_id, event)

    def reset(self) -> None:
        """Start a new stream with empty status, screen, and turn state."""
        self._state = CursorState()

    read = feed


def _normalize(
    tab_id: str,
    event: CursorEvent,
    state: CursorState,
    max_line: int,
) -> tuple[StreamItem, ...]:
    normalizer = state.normalizer_for(tab_id, max_line=max_line)
    items: list[StreamItem] = []
    for chunk in event.chunks:
        raw = chunk.encode("utf-8") if isinstance(chunk, str) else chunk
        _echo, completed = normalizer.push(raw)
        items.extend(_completed_items(tab_id, state, completed))
    for line in event.lines:
        _echo, completed = normalizer.push((line + "\n").encode("utf-8"))
        items.extend(_completed_items(tab_id, state, completed))
    if event.input is not None:
        text = (
            event.input.decode("utf-8", errors="replace")
            if isinstance(event.input, bytes)
            else event.input
        )
        status = observe_input(state, text)
        if status is not None:
            items.append(status_item(tab_id, status, state.last_visible_line))
    return tuple(items)


def _completed_items(
    tab_id: str,
    state: CursorState,
    completed: tuple[StreamItem, ...],
) -> tuple[StreamItem, ...]:
    items: list[StreamItem] = []
    for item in completed:
        if item.kind == LINE_KIND:
            text = line_text(item)
            if text is not None:
                state.remember(text)
                status = apply_line(state, text)
                if status is not None:
                    items.append(status_item(tab_id, status, text))
        items.append(item)
    return tuple(items)


def _require_tab(tab_id: str) -> None:
    if not tab_id:
        raise ValueError("tab_id must be a non-empty string")


CursorAdapter = CursorStreamAdapter

__all__ = [
    "AUTO_ALLOW",
    "AgentCapabilities",
    "CURSOR_CAPABILITIES",
    "CURSOR_SOURCE",
    "CursorAdapter",
    "CursorEvent",
    "CursorState",
    "CursorStreamAdapter",
    "DEFAULT_MAX_LINE",
    "ERROR",
    "IDLE",
    "LINE_KIND",
    "NATIVE",
    "NATIVE_PERMISSION",
    "SOURCE",
    "STATUS_KIND",
    "WAITING_APPROVAL",
    "WORKING",
    "capabilities",
    "normalize_cursor",
]
