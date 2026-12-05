"""Shared status transitions and text fields for OpenCode StreamItems.

Every item is bound to the verified tab and to the ``opencode`` source. A
transition updates the shared state first, then returns one item only when
the status actually changed. Optional string fields are copied from the
decoded SSE body without trusting a tab or session claim for identity.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.opencode_event_dto import OpenCodeState

SOURCE = "opencode"
STATUS_KIND = "status_change"
WORKING = "working"
WAITING_APPROVAL = "waiting_approval"
IDLE = "idle"
ERROR = "error"


def make_status_item(
    tab_id: str,
    state: OpenCodeState,
    status: str,
    event_type: str,
    payload_type: str,
    data: dict[str, JsonValue],
    extra: dict[str, JsonValue] | None = None,
) -> tuple[StreamItem, ...]:
    """Publish one status change, or nothing when the state is unchanged."""
    if state.status == status:
        return ()
    state.status = status
    payload: dict[str, JsonValue] = {
        "status": status,
        "event": event_type,
        "type": payload_type,
    }
    copy_text(payload, data, ("session_id", "sessionID", "parent_id", "parentID"))
    if extra is not None:
        payload.update(extra)
    return (_make(tab_id, payload),)


def session_id(data: dict[str, JsonValue]) -> str | None:
    return first_text(data, ("sessionID", "sessionId", "session_id"))


def parent_id(data: dict[str, JsonValue]) -> str | None:
    return first_text(data, ("parentID", "parentId", "parent_id"))


def request_id(data: dict[str, JsonValue]) -> str | None:
    return first_text(
        data,
        ("requestID", "requestId", "request_id", "permissionID", "permission_id", "id"),
    )


def first_text(data: dict[str, JsonValue], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = text(data.get(key))
        if value is not None:
            return value
    return None


def text(value: JsonValue | None) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def copy_text(
    payload: dict[str, JsonValue],
    source: dict[str, JsonValue],
    keys: tuple[str, ...],
) -> None:
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and value:
            payload[key] = value


def _make(tab_id: str, payload: dict[str, JsonValue]) -> StreamItem:
    return StreamItem(
        tab_id=tab_id,
        source=SOURCE,
        kind=STATUS_KIND,
        payload_json=JsonSerializer.dumps(payload),
    )


__all__ = [
    "ERROR",
    "IDLE",
    "SOURCE",
    "STATUS_KIND",
    "WAITING_APPROVAL",
    "WORKING",
    "copy_text",
    "first_text",
    "make_status_item",
    "parent_id",
    "request_id",
    "session_id",
    "text",
]
