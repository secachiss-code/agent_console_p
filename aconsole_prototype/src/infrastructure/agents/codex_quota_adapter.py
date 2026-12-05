"""Codex ``token_count`` windows as rate-limit StreamItems.

Only the ``primary`` and ``secondary`` windows are read, and only when
``window_minutes`` is 300 (5h) or 10080 (7d). Both ``used_percent`` and
``used_percentage`` are accepted; the fractional value is preserved and
exposed as ``used_percentage``. ``resets_at`` stays in seconds and is also
exposed as epoch milliseconds. A malformed window is skipped without hiding
its valid sibling.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.codex_stream_item import copy_text, integer, make_item, number

RATE_LIMIT_KIND = "rate_limit"
TOKEN_COUNT_EVENT = "token_count"

_WINDOWS: dict[int, str] = {300: "5h", 10080: "7d"}
_WINDOW_NAMES = ("primary", "secondary")


def rate_items(
    tab_id: str,
    payload: dict[str, JsonValue],
) -> tuple[StreamItem, ...]:
    """Return one rate-limit item per usable Codex window."""
    limits = payload.get("rate_limits")
    if not isinstance(limits, dict):
        return ()
    items: list[StreamItem] = []
    for name in _WINDOW_NAMES:
        raw_window = limits.get(name)
        if not isinstance(raw_window, dict):
            continue
        item = _rate_item(tab_id, name, raw_window, limits)
        if item is not None:
            items.append(item)
    return tuple(items)


def _rate_item(
    tab_id: str,
    name: str,
    window: dict[str, JsonValue],
    limits: dict[str, JsonValue],
) -> StreamItem | None:
    minutes = integer(window.get("window_minutes"))
    if minutes is None:
        return None
    kind = _WINDOWS.get(minutes)
    if kind is None:
        return None
    used = _used(window)
    if used is None:
        return None
    resets_at = integer(window.get("resets_at"))
    if resets_at is None:
        return None
    payload: dict[str, JsonValue] = {
        "type": TOKEN_COUNT_EVENT,
        "event": TOKEN_COUNT_EVENT,
        "window": name,
        "window_kind": kind,
        "window_minutes": minutes,
        "used_percentage": used,
        "rate_limit": kind,
        "resets_at": resets_at,
        "resets_at_epoch_ms": resets_at * 1000,
    }
    copy_text(payload, limits, ("limit_id",))
    return make_item(tab_id, RATE_LIMIT_KIND, payload)


def _used(window: dict[str, JsonValue]) -> float | None:
    used = number(window.get("used_percent"))
    if used is None:
        used = number(window.get("used_percentage"))
    return used


__all__ = ["RATE_LIMIT_KIND", "TOKEN_COUNT_EVENT", "rate_items"]
