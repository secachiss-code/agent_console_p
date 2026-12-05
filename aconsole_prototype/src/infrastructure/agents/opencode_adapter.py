"""OpenCode SSE updates as tab-bound StreamItems.

One input may contain a bare JSON value, one ``data:`` line, or several
newline-separated SSE lines. The event body is read from ``properties`` first
and falls back to ``data`` for the older fixture. A malformed line is skipped
without stopping the valid lines after it.

The stream adapter keeps one :class:`OpenCodeState` per tab: the root session
id, child-to-parent links, and the queue of pending permission IDs. Child
completion therefore never finishes the root turn, and a child permission
still moves the tab to ``waiting_approval``. The standalone
:func:`normalize_opencode` uses the state carried by its event so callers can
share it explicitly when they do not need the adapter.
"""

from __future__ import annotations

from typing import final

from contracts.stream_dto import StreamItem
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.opencode_event_dto import OpenCodeEvent, OpenCodeState
from infrastructure.agents.opencode_event_reader import event_bodies
from infrastructure.agents.opencode_session_adapter import (
    PERMISSION_ASKED,
    PERMISSION_REPLIED,
    SESSION_CREATED,
    SESSION_ERROR,
    SESSION_IDLE,
    SESSION_STATUS,
    session_items,
)
from infrastructure.agents.opencode_stream_item import (
    ERROR,
    IDLE,
    SOURCE,
    STATUS_KIND,
    WAITING_APPROVAL,
    WORKING,
)

RawEvent = OpenCodeEvent | bytes | str | dict[str, JsonValue]


@final
class OpenCodeStreamAdapter:
    """Normalize OpenCode SSE lines and keep the tab state between them."""

    def __init__(self, tab_id: str | None = None) -> None:
        self._tab_id: str | None = tab_id
        self._state: OpenCodeState = OpenCodeState()

    @property
    def status(self) -> str | None:
        return self._state.status

    @property
    def root_session_id(self) -> str | None:
        return self._state.root_session_id

    @property
    def pending_permissions(self) -> tuple[str, ...]:
        return self._state.pending_ids()

    @property
    def state(self) -> OpenCodeState:
        return self._state

    def feed(self, tab_id: str, raw: RawEvent) -> tuple[StreamItem, ...]:
        """Return items for one input chunk bound to the verified tab."""
        return _normalize(tab_id, raw, self._state)

    def push(self, raw: RawEvent) -> tuple[StreamItem, ...]:
        """Return items using the tab passed to the constructor."""
        return self.feed(self._bound_tab(), raw)

    def reset(self) -> None:
        """Start a new stream with empty session and permission state."""
        self._state = OpenCodeState()

    def _bound_tab(self) -> str:
        if self._tab_id is None:
            raise ValueError("tab_id is required for push")
        return self._tab_id

    read = feed


def normalize_opencode(tab_id: str, event: OpenCodeEvent) -> tuple[StreamItem, ...]:
    """Convert one OpenCode event into items bound to ``tab_id``.

    The event's own state is advanced, so a caller that constructs consecutive
    events with the same state gets the same session and permission tracking
    as :class:`OpenCodeStreamAdapter`.
    """
    return _normalize(tab_id, event, event.state)


def _normalize(
    tab_id: str,
    raw: RawEvent,
    state: OpenCodeState,
) -> tuple[StreamItem, ...]:
    _require_tab(tab_id)
    line = raw.line if isinstance(raw, OpenCodeEvent) else raw
    items: list[StreamItem] = []
    for body in event_bodies(line):
        if not isinstance(body, dict):
            continue
        event_type = _event_type(body)
        if event_type is None:
            continue
        data = _event_data(body)
        items.extend(session_items(tab_id, event_type, data, state))
    return tuple(items)


def _event_type(event: dict[str, JsonValue]) -> str | None:
    event_type = event.get("type")
    if isinstance(event_type, str) and event_type:
        return event_type
    value = _event_data(event).get("type")
    return value if isinstance(value, str) and value else None


def _event_data(event: dict[str, JsonValue]) -> dict[str, JsonValue]:
    properties = event.get("properties")
    if isinstance(properties, dict):
        return properties
    data = event.get("data")
    if isinstance(data, dict):
        return data
    return event


def _require_tab(tab_id: str) -> None:
    if not tab_id:
        raise ValueError("tab_id must be a non-empty string")


OpenCodeAdapter = OpenCodeStreamAdapter
OpenCodeParser = OpenCodeStreamAdapter

__all__ = [
    "ERROR",
    "IDLE",
    "OpenCodeAdapter",
    "OpenCodeEvent",
    "OpenCodeParser",
    "OpenCodeState",
    "OpenCodeStreamAdapter",
    "PERMISSION_ASKED",
    "PERMISSION_REPLIED",
    "SESSION_CREATED",
    "SESSION_ERROR",
    "SESSION_IDLE",
    "SESSION_STATUS",
    "SOURCE",
    "STATUS_KIND",
    "WAITING_APPROVAL",
    "WORKING",
    "normalize_opencode",
]
