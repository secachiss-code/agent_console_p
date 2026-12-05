"""Turn SSE lines into decoded JSON bodies without trusting any single line.

A line may be a bare JSON value or a ``data:`` field. ``event:``, ``id:``,
``retry:``, and comment lines carry no JSON and are ignored. The whole input
is tried first, so a pretty-printed object still works; otherwise every line
is parsed on its own. A malformed line is skipped and never hides the valid
lines after it.
"""

from __future__ import annotations

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

_DATA_FIELD = "data:"
_SKIP_FIELDS = frozenset({"event", "id", "retry"})


def event_bodies(value: bytes | str | dict[str, JsonValue]) -> tuple[JsonValue, ...]:
    """Return decoded JSON values carried by one input chunk."""
    if isinstance(value, dict):
        return (value,)
    text = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
    text = text.strip().lstrip("\ufeff")
    if not text:
        return ()
    whole = parse_json(text)
    if whole is not None:
        return expand(whole)
    found: list[JsonValue] = []
    for raw_line in text.splitlines():
        payload = sse_payload(raw_line.strip())
        if payload is None:
            continue
        parsed = parse_json(payload)
        if parsed is not None:
            found.extend(expand(parsed))
    return tuple(found)


def parse_json(text: str) -> JsonValue:
    """Return a decoded value, or ``None`` when the text is not valid JSON."""
    if not text:
        return None
    try:
        return JsonSerializer.loads(text)
    except AconsoleError:
        return None


def expand(value: JsonValue) -> tuple[JsonValue, ...]:
    """Treat a JSON array as several events and a single value as one."""
    if isinstance(value, list):
        return tuple(value)
    return (value,)


def sse_payload(line: str) -> str | None:
    """Return the JSON text of one SSE line, or ``None`` when there is none."""
    if not line or line.startswith(":"):
        return None
    if line.startswith(_DATA_FIELD):
        return line[len(_DATA_FIELD) :].lstrip(" ")
    name, separator, _value = line.partition(":")
    if separator and name in _SKIP_FIELDS:
        return None
    return line


__all__ = ["event_bodies", "expand", "parse_json", "sse_payload"]
