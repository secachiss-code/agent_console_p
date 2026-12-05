"""One completed Codex rollout line handed from P15 to the adapter."""

from __future__ import annotations

from dataclasses import dataclass

from core.tools.json_text_parser import JsonValue


@dataclass(frozen=True, slots=True)
class RolloutEvent:
    """A finished rollout line, already separated from the unfinished tail.

    ``line`` is normally the raw UTF-8 JSON line. A decoded object is also
    accepted for callers that already parsed the line. Newline-separated JSON
    values are processed in order.
    """

    line: bytes | str | dict[str, JsonValue]


__all__ = ["RolloutEvent"]
