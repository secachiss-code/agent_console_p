"""The words, session and token counts in the JSON lines a headless CLI printed."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TypeGuard


@dataclass(frozen=True, slots=True)
class AgentAnswer:
    ok: bool
    text: str
    """The agent's last words, or the reason it failed."""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float = 0.0
    tokens_write: int = 0
    session: str = ""
    """The id the CLI gave its own session."""
    model: str = ""
    """The model the CLI said it used."""
    exit_code: int | None = None


def read_answer(output: str) -> AgentAnswer:
    """Take the words and the usage from the JSON or JSON lines a CLI printed."""
    text, ok = "", True
    tokens = [0, 0, 0, 0]
    cost = 0.0
    for line in output.splitlines():
        event = json_object(line)
        if event is None:
            continue
        kind = event.get("type")
        part = dict_of(event.get("part")) or {}
        item = dict_of(event.get("item")) or {}
        usage = dict_of(event.get("usage")) or dict_of(part.get("tokens"))
        if kind == "result":  # Claude Code
            text, ok = str(event.get("result", "")), event.get("is_error") is not True
            cost += _number(event.get("total_cost_usd"))
        elif kind == "item.completed" and item.get("type") == "agent_message":  # Codex
            text = str(item.get("text", ""))
        elif kind == "text" and part.get("text"):  # OpenCode
            text = str(part.get("text"))
        elif kind in ("error", "turn.failed"):
            text, ok = str(event.get("message") or event.get("error") or line)[:500], False
        if kind == "step_finish":
            cost += _number(part.get("cost"))
        if usage is not None and kind in ("result", "turn.completed", "step_finish"):
            cache = dict_of(usage.get("cache")) or {}
            tokens[0] += int(_number(usage.get("input_tokens", usage.get("input"))))
            tokens[1] += int(_number(usage.get("output_tokens", usage.get("output"))))
            tokens[2] += int(_number(usage.get("cache_read_input_tokens"))
                             + _number(usage.get("cached_input_tokens"))
                             + _number(cache.get("read")))
            tokens[3] += int(_number(usage.get("cache_creation_input_tokens"))
                             + _number(cache.get("write")))
    return AgentAnswer(ok, text.strip()[-4000:], tokens[0], tokens[1], tokens[2], cost,
                       tokens[3])


def json_object(line: str) -> dict[str, object] | None:
    try:
        decoded: object = json.loads(line)  # pyright: ignore[reportAny]
    except ValueError:
        return None
    return dict_of(decoded)


def dict_of(value: object) -> dict[str, object] | None:
    return value if _isdict_of(value) else None


def _isdict_of(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0
