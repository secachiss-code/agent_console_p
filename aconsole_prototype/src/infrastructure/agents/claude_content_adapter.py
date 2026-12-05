"""Recorded Claude stream-json content blocks as typed StreamItems.

A block keeps the kind that Claude used: ``tool_use``, ``text``, ``thinking``,
or ``tool_result``. Both a bare block and an assistant/user message with a
``content`` list are accepted. ``None`` means the event is not content, so the
hook adapter can apply its own fallback without guessing. Items are bound to
the verified tab and never to an id claimed in the body.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

SOURCE = "claude"
TOOL_KIND = "tool_use"
TEXT_KIND = "text"
TOOL_RESULT_KIND = "tool_result"
THINKING_KIND = "thinking"
_CONTENT_TYPES = frozenset({TOOL_KIND, TEXT_KIND, TOOL_RESULT_KIND, THINKING_KIND})


def content_items(
    tab_id: str,
    event: dict[str, JsonValue],
) -> tuple[StreamItem, ...] | None:
    """Return content items, or ``None`` when the event is not content."""
    event_type = event.get("type")
    if isinstance(event_type, str) and event_type in _CONTENT_TYPES:
        return (_content_item(tab_id, event_type, event, _text(event.get("role"))),)
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    blocks = message.get("content")
    if not isinstance(blocks, list):
        return None
    role = _text(message.get("role"))
    found: list[StreamItem] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if isinstance(block_type, str) and block_type in _CONTENT_TYPES:
            found.append(_content_item(tab_id, block_type, block, role))
    return tuple(found)


def _content_item(
    tab_id: str,
    kind: str,
    source: dict[str, JsonValue],
    role: str | None,
) -> StreamItem:
    payload: dict[str, JsonValue] = {"type": kind}
    if role is not None:
        payload["role"] = role
    if kind == TOOL_KIND:
        _copy_text(payload, source, ("tool_use_id", "id", "tool_name", "name"))
        for key in ("input", "tool_input"):
            if key in source:
                payload[key] = source[key]
        if "tool_name" in payload and "name" not in payload:
            payload["name"] = payload["tool_name"]
    elif kind in (TEXT_KIND, THINKING_KIND):
        payload["text"] = _text(source.get("text")) or _text(source.get("content")) or ""
    elif kind == TOOL_RESULT_KIND:
        _copy_text(payload, source, ("tool_use_id", "is_error"))
        if "content" in source:
            payload["content"] = source["content"]
    return _make(tab_id, kind, payload)


def _copy_text(
    payload: dict[str, JsonValue],
    source: dict[str, JsonValue],
    keys: tuple[str, ...],
) -> None:
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and value:
            payload[key] = value


def _text(value: JsonValue | None) -> str | None:
    return value if isinstance(value, str) and value else None


def _make(tab_id: str, kind: str, payload: dict[str, JsonValue]) -> StreamItem:
    return StreamItem(
        tab_id=tab_id,
        source=SOURCE,
        kind=kind,
        payload_json=JsonSerializer.dumps(payload),
    )


__all__ = [
    "TEXT_KIND",
    "THINKING_KIND",
    "TOOL_KIND",
    "TOOL_RESULT_KIND",
    "content_items",
]
