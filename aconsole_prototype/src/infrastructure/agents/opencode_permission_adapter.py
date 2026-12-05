"""OpenCode permission requests as a queue of pending status changes.

A request is visible when its session belongs to the root turn, including a
child session. The queue stores the original child session, so a reply can be
matched by its own request ID. Only the last reply changes the status back to
``working``; replies for unknown IDs are ignored.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.opencode_event_dto import OpenCodeState
from infrastructure.agents.opencode_stream_item import (
    WAITING_APPROVAL,
    WORKING,
    make_status_item,
    request_id,
    session_id,
)


def permission_items(
    tab_id: str,
    event_type: str,
    data: dict[str, JsonValue],
    state: OpenCodeState,
) -> tuple[StreamItem, ...]:
    """Apply ``permission.asked`` or ``permission.replied`` to the queue."""
    request = request_id(data)
    if request is None:
        return ()
    session = session_id(data)
    if event_type == "permission.asked":
        state.pending_permissions[request] = session or state.root_session_id or ""
        return make_status_item(
            tab_id,
            state,
            WAITING_APPROVAL,
            event_type,
            "permission",
            data,
            _permission_extra(data, session, state),
        )
    if request not in state.pending_permissions:
        return ()
    del state.pending_permissions[request]
    if state.pending_permissions:
        return ()
    return make_status_item(
        tab_id,
        state,
        WORKING,
        event_type,
        "permission",
        data,
        _permission_extra(data, session, state),
    )


def _permission_extra(
    data: dict[str, JsonValue],
    session: str | None,
    state: OpenCodeState,
) -> dict[str, JsonValue]:
    extra: dict[str, JsonValue] = {"permission": data}
    request = request_id(data)
    if request is not None:
        extra["request_id"] = request
    if session is not None:
        extra["session_id"] = session
        parent = state.children.get(session)
        if parent is not None:
            extra["parent_session_id"] = parent
    root = state.root_session_id
    if root is not None:
        extra["root_session_id"] = root
    if "response" in data:
        extra["response"] = data["response"]
    return extra


__all__ = ["permission_items"]
