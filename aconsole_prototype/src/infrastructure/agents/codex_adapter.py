"""Codex rollout events as tab-bound StreamItems.

A rollout line is one JSON object. Only the outer ``type=event_msg`` carries
provider events; every other line, including ``session_meta``, produces no
item. The inner ``payload.type`` selects the mapping:

* ``token_count`` becomes one ``rate_limit`` item per known window through
  :mod:`infrastructure.agents.codex_quota_adapter`.
* ``exec_command_end`` becomes one ``command_end`` item with a structured
  integer ``exit_code`` through
  :mod:`infrastructure.agents.codex_command_adapter`.

:class:`RolloutEvent` wraps one completed line from P15. The producer holds
the unfinished tail and resets its cursor on rotation or truncation, so this
module never sees a partial line and never replays a rotated file.
:class:`CodexRolloutAdapter` connects that cursor to the conversion, including
P15 line-limit diagnostics.
"""

from __future__ import annotations

from pathlib import Path
from typing import final

from contracts.stream_dto import StreamItem
from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.codex_command_adapter import (
    COMMAND_END_KIND,
    EXEC_COMMAND_END_EVENT,
    command_items,
)
from infrastructure.agents.codex_quota_adapter import (
    RATE_LIMIT_KIND,
    TOKEN_COUNT_EVENT,
    rate_items,
)
from infrastructure.agents.codex_rollout_event_dto import RolloutEvent
from infrastructure.agents.codex_rollout_tail import CodexRolloutTail, LineLimit
from infrastructure.agents.codex_stream_item import SOURCE, make_item
from infrastructure.pty.stream_normalizer import LIMIT_KIND

DEFAULT_MAX_LINE = 1_048_576


@final
class CodexRolloutAdapter:
    """Read complete rollout lines through P15 and convert each one."""

    def __init__(self, *, max_line: int = DEFAULT_MAX_LINE) -> None:
        self._tail: CodexRolloutTail = CodexRolloutTail(max_line=max_line)

    @property
    def source_id(self) -> str | None:
        return self._tail.source_id

    @property
    def position(self) -> int:
        return self._tail.position

    @property
    def tail(self) -> bytes:
        return self._tail.tail

    def read(self, tab_id: str, path: Path) -> tuple[StreamItem, ...]:
        """Return items for the lines completed by the new bytes of ``path``."""
        _require_tab(tab_id)
        items: list[StreamItem] = []
        for found in self._tail.read(path):
            if isinstance(found, LineLimit):
                items.append(_limit_item(tab_id, found))
                continue
            items.extend(normalize_codex(tab_id, RolloutEvent(line=found)))
        return tuple(items)


def normalize_codex(
    tab_id: str,
    event: RolloutEvent | LineLimit,
) -> tuple[StreamItem, ...]:
    """Convert one completed Codex rollout event into items bound to ``tab_id``."""
    _require_tab(tab_id)
    if isinstance(event, LineLimit):
        return (_limit_item(tab_id, event),)
    items: list[StreamItem] = []
    for body in _bodies(event.line):
        if isinstance(body, dict):
            items.extend(_body_items(tab_id, body))
    return tuple(items)


def _bodies(value: bytes | str | dict[str, JsonValue]) -> tuple[JsonValue, ...]:
    if isinstance(value, dict):
        return (value,)
    text = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
    text = text.strip()
    if not text:
        return ()
    whole = _parse(text)
    if whole is not None:
        return _expand(whole)
    found: list[JsonValue] = []
    for line in text.splitlines():
        parsed = _parse(line.strip())
        if parsed is not None:
            found.extend(_expand(parsed))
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


def _body_items(
    tab_id: str,
    body: dict[str, JsonValue],
) -> tuple[StreamItem, ...]:
    if body.get("type") != "event_msg":
        return ()
    payload = body.get("payload")
    if not isinstance(payload, dict):
        return ()
    event_type = payload.get("type")
    if event_type == TOKEN_COUNT_EVENT:
        return rate_items(tab_id, payload)
    if event_type == EXEC_COMMAND_END_EVENT:
        return command_items(tab_id, payload)
    return ()


def _limit_item(tab_id: str, limit: LineLimit) -> StreamItem:
    return make_item(
        tab_id,
        LIMIT_KIND,
        {"max_line": limit.max_line, "reason": limit.reason},
    )


def _require_tab(tab_id: str) -> None:
    if not tab_id:
        raise ValueError("tab_id must be a non-empty string")


CodexAdapter = CodexRolloutAdapter

__all__ = [
    "COMMAND_END_KIND",
    "CodexAdapter",
    "CodexRolloutAdapter",
    "DEFAULT_MAX_LINE",
    "EXEC_COMMAND_END_EVENT",
    "RATE_LIMIT_KIND",
    "RolloutEvent",
    "SOURCE",
    "TOKEN_COUNT_EVENT",
    "normalize_codex",
]
