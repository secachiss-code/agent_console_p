"""Claude statusline rate windows as separate StreamItems.

One item is emitted for each present ``five_hour`` or ``seven_day`` window.
``used_percentage`` stays fractional. ``resets_at`` is epoch seconds and is
converted to ``resets_at_epoch_ms`` once; an already-millisecond field is
passed through without a second multiplication. Items are bound to the
verified tab and to the ``claude`` source.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

SOURCE = "claude"
RATE_LIMIT_KIND = "rate_limit"
_WINDOWS = (("five_hour", "5h"), ("seven_day", "7d"))


def rate_items(
    tab_id: str,
    limits: dict[str, JsonValue],
) -> tuple[StreamItem, ...]:
    """Return one item per usable rate window."""
    items: list[StreamItem] = []
    for window, alias in _WINDOWS:
        raw_window = limits.get(window)
        if not isinstance(raw_window, dict):
            continue
        used = _number(raw_window.get("used_percentage"))
        if used is None:
            continue
        payload: dict[str, JsonValue] = {
            "window": window,
            "window_kind": alias,
            "used_percentage": used,
            "rate_limit": alias,
        }
        reset_ms = _reset_ms(raw_window)
        if reset_ms is not None:
            payload["resets_at_epoch_ms"] = reset_ms
        items.append(_make(tab_id, payload))
    return tuple(items)


def _reset_ms(window: dict[str, JsonValue]) -> int | None:
    already_ms = _number(window.get("resets_at_epoch_ms"))
    if already_ms is not None:
        return int(already_ms)
    seconds = _number(window.get("resets_at"))
    if seconds is None:
        return None
    return int(seconds * 1000)


def _number(value: JsonValue | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _make(tab_id: str, payload: dict[str, JsonValue]) -> StreamItem:
    return StreamItem(
        tab_id=tab_id,
        source=SOURCE,
        kind=RATE_LIMIT_KIND,
        payload_json=JsonSerializer.dumps(payload),
    )


__all__ = ["RATE_LIMIT_KIND", "rate_items"]
