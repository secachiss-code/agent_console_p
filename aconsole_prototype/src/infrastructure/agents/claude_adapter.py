"""Claude hook and statusline events as one tab-bound StreamItem stream.

The hook source is read from ``hook_event_name`` and mapped by the local
matrix. A statusline is a separate source carrying the five-hour and seven-day
windows. An unknown event becomes a ``hook`` fallback item with no ``status``
field, so it cannot move the tab. Rate windows keep the fractional
``used_percentage`` and convert ``resets_at`` from epoch seconds to epoch
milliseconds exactly once. Every item is bound to the verified ``tab_id`` and
to the ``claude`` source; a tab claimed inside the body is never trusted.

Recorded stream-json content is delegated to
:func:`infrastructure.agents.claude_content_adapter.content_items`. One input
may carry several newline-separated JSON values, and a malformed line does not
stop the lines after it.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.claude_content_adapter import (
    TEXT_KIND,
    THINKING_KIND,
    TOOL_KIND,
    TOOL_RESULT_KIND,
    content_items,
)
from infrastructure.agents.claude_statusline_adapter import RATE_LIMIT_KIND, rate_items

SOURCE = "claude"
STATUS_KIND = "status_change"
FALLBACK_KIND = "hook"

CLAUDE_HOOK_STATES: dict[str, str] = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PermissionRequest": "waiting_approval",
    "Notification": "waiting_input",
    "SubagentStop": "working",
    "Stop": "idle",
    "SessionEnd": "idle",
    "StopFailure": "error",
}

_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PermissionRequest"})
_TEXT_KEYS = ("prompt", "message", "last_assistant_message", "text")


def normalize_claude(tab_id: str, raw: bytes) -> tuple[StreamItem, ...]:
    """Convert one Claude packet into items bound to ``tab_id``."""
    if not tab_id:
        raise ValueError("tab_id must be a non-empty string")
    items: list[StreamItem] = []
    for event in _events(raw):
        if isinstance(event, dict):
            items.extend(_event_items(tab_id, event))
        else:
            items.append(_fallback(tab_id, None, event))
    return tuple(items)


def _events(raw: bytes) -> tuple[JsonValue, ...]:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return ()
    whole = _parse(text)
    if whole is not None:
        return _expand(whole)
    found: list[JsonValue] = []
    for line in text.splitlines():
        value = _parse(line.strip())
        if value is not None:
            found.extend(_expand(value))
    return tuple(found)


def _parse(text: str) -> JsonValue:
    if not text:
        return None
    try:
        return JsonSerializer.loads(text)
    except AconsoleError:
        return None


def _expand(value: JsonValue) -> tuple[JsonValue, ...]:
    if isinstance(value, list):
        return tuple(value)
    return (value,)


def _event_items(tab_id: str, event: dict[str, JsonValue]) -> tuple[StreamItem, ...]:
    hook = event.get("hook_event_name")
    if isinstance(hook, str):
        return _hook_items(tab_id, event, hook)
    limits = event.get("rate_limits")
    if isinstance(limits, dict):
        return rate_items(tab_id, limits)
    content = content_items(tab_id, event)
    if content is not None:
        return content
    event_type = event.get("type")
    return (_fallback(tab_id, event_type if isinstance(event_type, str) else None, event),)


def _hook_items(
    tab_id: str,
    event: dict[str, JsonValue],
    hook: str,
) -> tuple[StreamItem, ...]:
    state = CLAUDE_HOOK_STATES.get(hook)
    if state is None:
        return (_fallback(tab_id, hook, event),)
    payload: dict[str, JsonValue] = {
        "status": state,
        "event": hook,
        "hook_event_name": hook,
        "type": _hook_type(hook, event),
    }
    _copy_text(payload, event, ("session_id",))
    if hook in _TOOL_EVENTS:
        _copy_text(payload, event, ("tool_name", "tool_use_id"))
        if "tool_input" in event:
            payload["tool_input"] = event["tool_input"]
        if "tool_name" in payload:
            payload["name"] = payload["tool_name"]
    text = _event_text(event)
    if text is not None:
        payload["text"] = text
    return (_make(tab_id, STATUS_KIND, payload),)


def _hook_type(hook: str, event: dict[str, JsonValue]) -> str:
    if hook in _TOOL_EVENTS:
        return TOOL_KIND
    if _event_text(event) is not None:
        return TEXT_KIND
    return "status"


def _event_text(event: dict[str, JsonValue]) -> str | None:
    for key in _TEXT_KEYS:
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _fallback(tab_id: str, event_name: str | None, event: JsonValue) -> StreamItem:
    payload: dict[str, JsonValue] = {"type": FALLBACK_KIND, "fallback": True}
    if event_name is not None:
        payload["event"] = event_name
        payload["hook_event_name"] = event_name
    if isinstance(event, dict):
        _copy_text(payload, event, ("session_id", "tool_name"))
    return _make(tab_id, FALLBACK_KIND, payload)


def _copy_text(
    payload: dict[str, JsonValue],
    source: dict[str, JsonValue],
    keys: tuple[str, ...],
) -> None:
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and value:
            payload[key] = value


def _make(tab_id: str, kind: str, payload: dict[str, JsonValue]) -> StreamItem:
    return StreamItem(
        tab_id=tab_id,
        source=SOURCE,
        kind=kind,
        payload_json=JsonSerializer.dumps(payload),
    )


__all__ = [
    "CLAUDE_HOOK_STATES",
    "FALLBACK_KIND",
    "RATE_LIMIT_KIND",
    "SOURCE",
    "STATUS_KIND",
    "TEXT_KIND",
    "THINKING_KIND",
    "TOOL_KIND",
    "TOOL_RESULT_KIND",
    "normalize_claude",
]
