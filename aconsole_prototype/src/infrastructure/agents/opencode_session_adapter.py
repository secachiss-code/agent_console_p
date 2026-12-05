"""OpenCode session, execution, and permission events as status changes.

The root session owns the turn status. ``session.created`` links a child to
its parent, and every later descendant resolves to that root through the
stored chain. A successful child therefore emits nothing, while a permission
asked by a child still moves the tab to ``waiting_approval`` through
:mod:`infrastructure.agents.opencode_permission_adapter`.

A repeated start cannot hide an open request, and root completion waits for
the last permission reply instead of publishing ``idle`` early.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.opencode_event_dto import OpenCodeState
from infrastructure.agents.opencode_permission_adapter import permission_items
from infrastructure.agents.opencode_stream_item import (
    ERROR,
    IDLE,
    WORKING,
    make_status_item,
    parent_id,
    session_id,
    text,
)

SESSION_CREATED = "session.created"
SESSION_STATUS = "session.status"
SESSION_IDLE = "session.idle"
SESSION_ERROR = "session.error"
PERMISSION_ASKED = "permission.asked"
PERMISSION_REPLIED = "permission.replied"

_ACTIVE = frozenset(
    {
        "session.execution.started",
        "session.execution.running",
        "session.execution.resumed",
    }
)
_SUCCEEDED = frozenset(
    {
        "session.execution.succeeded",
        "session.execution.completed",
        SESSION_IDLE,
    }
)
_FAILED = frozenset(
    {
        "session.execution.failed",
        "session.execution.error",
        SESSION_ERROR,
    }
)
_REPORTED_STATUS = {
    "busy": WORKING,
    "running": WORKING,
    "working": WORKING,
    "idle": IDLE,
    "error": ERROR,
}


def session_items(
    tab_id: str,
    event_type: str,
    data: dict[str, JsonValue],
    state: OpenCodeState,
) -> tuple[StreamItem, ...]:
    """Apply one OpenCode event to the tab state and return its item."""
    if event_type == SESSION_CREATED:
        _remember_created(data, state)
        return ()
    if event_type in _ACTIVE or event_type in _SUCCEEDED or event_type in _FAILED:
        return _execution_items(tab_id, event_type, data, state)
    if event_type == SESSION_STATUS:
        return _execution_items(tab_id, event_type, data, state)
    if event_type in (PERMISSION_ASKED, PERMISSION_REPLIED):
        return permission_items(tab_id, event_type, data, state)
    return ()


def _remember_created(data: dict[str, JsonValue], state: OpenCodeState) -> None:
    session = session_id(data)
    parent = parent_id(data)
    if session is None:
        return
    if parent is not None and parent != session:
        state.remember_child(session, parent)
        return
    if state.root_session_id is None:
        state.root_session_id = session


def _execution_items(
    tab_id: str,
    event_type: str,
    data: dict[str, JsonValue],
    state: OpenCodeState,
) -> tuple[StreamItem, ...]:
    session = session_id(data)
    root = state.root_session_id
    if root is None and session is not None:
        root = state.root_of(session)
        state.root_session_id = root
    if session is not None and root is not None and session != root:
        return ()
    status = _execution_status(event_type, data, state)
    if status is None:
        return ()
    return make_status_item(tab_id, state, status, event_type, "status", data)


def _execution_status(
    event_type: str,
    data: dict[str, JsonValue],
    state: OpenCodeState,
) -> str | None:
    if state.pending_permissions:
        return None
    if event_type in _ACTIVE:
        return WORKING
    if event_type in _SUCCEEDED:
        return IDLE
    if event_type in _FAILED:
        return ERROR
    reported = text(data.get("status"))
    return None if reported is None else _REPORTED_STATUS.get(reported)


__all__ = [
    "PERMISSION_ASKED",
    "PERMISSION_REPLIED",
    "SESSION_CREATED",
    "SESSION_ERROR",
    "SESSION_IDLE",
    "SESSION_STATUS",
    "session_items",
]
