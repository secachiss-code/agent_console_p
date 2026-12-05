"""Project Cursor's cleaned visible lines onto status and turn state.

The terminal prompt is the only evidence Cursor gives. A line asking for a
native approval moves the tab to ``waiting_approval``; a completion line moves
it to ``idle``. The echoed answer line is content, not a new turn. Input only
starts a turn after a newline and only when it is not an approval answer.
"""

from __future__ import annotations

import re

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.cursor_event_dto import (
    IDLE,
    SOURCE,
    WAITING_APPROVAL,
    WORKING,
    CursorState,
)

STATUS_KIND = "status_change"
_APPROVAL = re.compile(
    "|".join(
        (
            r"\[y/n\]",
            r"\(y/n\)",
            r"run command\?",
            r"do you want to proceed\?",
            r"allow\s+this\s+action",
            r"^\W*(?:allow|approve)\b",
            r"password:",
        )
    ),
    re.IGNORECASE | re.MULTILINE,
)
_DONE = re.compile(r"^\W*(?:done|complete[d]?|finished|ready)\b", re.IGNORECASE)
_ANSWERS = frozenset({"y", "yes", "n", "no", "a", "allow", "once", "deny", "1", "2"})


def line_text(item: StreamItem) -> str | None:
    """Read the visible text from one P08 ``line`` item."""
    try:
        payload = JsonSerializer.loads(item.payload_json)
    except Exception:  # pragma: no cover - P08 always emits valid JSON
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("text")
    return value if isinstance(value, str) and value else None


def apply_line(state: CursorState, line: str) -> str | None:
    """Update the projected status from one visible line."""
    stripped = line.strip()
    if not stripped:
        return None
    folded = stripped.casefold()
    if state.expected_echo is not None and folded == state.expected_echo:
        state.expected_echo = None
        return None
    status = _classify(stripped)
    if status is None or not state.mark_status(status):
        return None
    return status


def observe_input(state: CursorState, text: str) -> str | None:
    """Consume terminal input and report a real turn start, if any."""
    state.pending_input += text
    if "\r" not in text and "\n" not in text:
        return None
    submitted = state.pending_input.replace("\r", "\n").split("\n", 1)[0].strip()
    state.pending_input = ""
    if not submitted:
        return None
    folded = submitted.casefold()
    if state.status == WAITING_APPROVAL and folded in _ANSWERS:
        state.expected_echo = folded
        return None
    state.expected_echo = None
    state.turns += 1
    return WORKING if state.mark_status(WORKING) else None


def status_item(tab_id: str, status: str, line: str) -> StreamItem:
    """Bind one projected status to the verified tab and to Cursor."""
    payload: dict[str, JsonValue] = {
        "status": status,
        "event": "screen_probe",
        "type": "screen",
        "line": line,
        "text": line,
    }
    return StreamItem(
        tab_id=tab_id,
        source=SOURCE,
        kind=STATUS_KIND,
        payload_json=JsonSerializer.dumps(payload),
    )


def _classify(line: str) -> str | None:
    if _APPROVAL.search(line) is not None:
        return WAITING_APPROVAL
    if _DONE.search(line) is not None:
        return IDLE
    return None


__all__ = [
    "STATUS_KIND",
    "apply_line",
    "line_text",
    "observe_input",
    "status_item",
]
