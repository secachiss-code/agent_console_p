"""Context-window calculations for structured CLI conversations."""

from __future__ import annotations

from core.tools.json_text_parser import JsonValue


def context_percent(used: JsonValue, limit: JsonValue) -> float | None:
    if isinstance(used, (int, float)) and isinstance(limit, (int, float)) and limit > 0:
        return max(0.0, min(100.0, 100 * used / limit))
    return None


def claude_context(usage: dict[str, JsonValue], limit: JsonValue) -> float | None:
    used = sum(
        value
        for name in (
            "input_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
            "output_tokens",
        )
        if isinstance(value := usage.get(name), (int, float))
    )
    return context_percent(used, limit) if usage else None
