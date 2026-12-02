"""Normalization helpers for routing model profile configuration."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import TypeGuard

from domain.enums.domain_enums import NodeLevel

ALL_LEVELS = frozenset(NodeLevel)
_FALSE_STRINGS = frozenset({"", "0", "false", "no", "off", "unavailable", "disabled"})


def text(value: object) -> str | None:
    """Return a non-empty trimmed string for string and integer values."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def truth(value: object, *, default: bool) -> bool:
    """Interpret a configured flag without accepting an absent value as false."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.casefold() not in _FALSE_STRINGS
    return bool(value)


def level_set(value: object) -> frozenset[NodeLevel]:
    """Normalize a single level or an iterable of levels."""
    if value is None:
        return ALL_LEVELS
    if isinstance(value, (NodeLevel, int, str)):
        single = _coerce_level(value)
        return frozenset() if single is None else frozenset({single})
    if _is_mapping(value):
        return _levels_from(value.keys())
    if _is_iterable(value):
        return _levels_from(value)
    single = _coerce_level(value)
    return frozenset() if single is None else frozenset({single})


def capability_set(raw: object) -> frozenset[str]:
    """Normalize capabilities from a string, a mapping, or an iterable."""
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        item = text(raw)
        return frozenset() if item is None else frozenset({item})
    if _is_mapping(raw):
        capabilities: set[str] = set()
        for key, enabled in raw.items():
            item = text(key)
            if item is not None and truth(enabled, default=False):
                capabilities.add(item)
        return frozenset(capabilities)
    if _is_iterable(raw):
        found: set[str] = set()
        for value in raw:
            item = text(value)
            if item is not None:
                found.add(item)
        return frozenset(found)
    item = text(raw)
    return frozenset() if item is None else frozenset({item})


def freeze_cursors(raw: object) -> Mapping[str, str]:
    """Copy cursor entries into an immutable provider-to-cursor mapping."""
    cursors: dict[str, str] = {}
    merge_cursors(cursors, raw)
    return MappingProxyType(cursors)


def merge_cursors(target: dict[str, str], raw: object) -> None:
    """Add cursor entries, keeping the first value configured for a provider."""
    if raw is None:
        return
    if _is_pair(raw):
        _add_cursor(target, raw[0], raw[1])
        return
    if _is_mapping(raw):
        for provider, cursor in raw.items():
            _add_cursor(target, provider, cursor)
        return
    if _is_iterable(raw):
        for item in raw:
            if _is_pair(item):
                _add_cursor(target, item[0], item[1])


def _add_cursor(target: dict[str, str], provider: object, cursor: object) -> None:
    provider_id = text(provider)
    cursor_value = text(cursor)
    if provider_id is not None and cursor_value is not None and provider_id not in target:
        target[provider_id] = cursor_value


def _levels_from(values: Iterable[object]) -> frozenset[NodeLevel]:
    levels: set[NodeLevel] = set()
    for value in values:
        single = _coerce_level(value)
        if single is not None:
            levels.add(single)
    return frozenset(levels)


def _coerce_level(value: object) -> NodeLevel | None:
    try:
        return NodeLevel.coerce(value)
    except TypeError, ValueError:
        return None


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _is_iterable(value: object) -> TypeGuard[Iterable[object]]:
    return isinstance(value, Iterable) and not isinstance(value, (str, bytes))


def _is_pair(value: object) -> TypeGuard[tuple[object, object]]:
    return isinstance(value, tuple) and len(value) == 2  # pyright: ignore[reportUnknownArgumentType]


__all__ = [
    "ALL_LEVELS",
    "capability_set",
    "freeze_cursors",
    "level_set",
    "merge_cursors",
    "text",
    "truth",
]
