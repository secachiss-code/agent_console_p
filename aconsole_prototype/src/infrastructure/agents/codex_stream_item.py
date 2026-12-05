"""Codex source binding and shared typed values for StreamItem construction.

Every Codex item is bound to the verified tab passed by the caller and to the
``codex`` source. A tab claimed inside a rollout line is never trusted.
"""

from __future__ import annotations

import math

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

SOURCE = "codex"


def make_item(tab_id: str, kind: str, payload: dict[str, JsonValue]) -> StreamItem:
    return StreamItem(
        tab_id=tab_id,
        source=SOURCE,
        kind=kind,
        payload_json=JsonSerializer.dumps(payload),
    )


def copy_text(
    payload: dict[str, JsonValue],
    source: dict[str, JsonValue],
    keys: tuple[str, ...],
) -> None:
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and value:
            payload[key] = value


def number(value: JsonValue | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    found = float(value)
    return found if math.isfinite(found) else None


def integer(value: JsonValue | None) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


__all__ = ["SOURCE", "copy_text", "integer", "make_item", "number"]
