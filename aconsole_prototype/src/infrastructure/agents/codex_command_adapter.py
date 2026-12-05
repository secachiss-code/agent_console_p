"""Codex ``exec_command_end`` as a structured command-completion StreamItem.

The event type and the integer ``exit_code`` are kept as separate payload
fields. A missing or non-numeric code produces no item, so a malformed
completion cannot look like a successful command. Optional command, call id,
and working directory text is copied when present.
"""

from __future__ import annotations

from contracts.stream_dto import StreamItem
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.codex_stream_item import copy_text, integer, make_item

COMMAND_END_KIND = "command_end"
EXEC_COMMAND_END_EVENT = "exec_command_end"

_COMMAND_TEXT_KEYS = ("command", "call_id", "cwd")


def command_items(
    tab_id: str,
    payload: dict[str, JsonValue],
) -> tuple[StreamItem, ...]:
    """Return a completion item when ``exit_code`` is a valid integer."""
    exit_code = integer(payload.get("exit_code"))
    if exit_code is None:
        return ()
    body: dict[str, JsonValue] = {
        "type": EXEC_COMMAND_END_EVENT,
        "event": EXEC_COMMAND_END_EVENT,
        "exit_code": exit_code,
    }
    copy_text(body, payload, _COMMAND_TEXT_KEYS)
    return (make_item(tab_id, COMMAND_END_KIND, body),)


__all__ = ["COMMAND_END_KIND", "EXEC_COMMAND_END_EVENT", "command_items"]
