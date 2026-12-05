"""P09: Claude hooks, statusline, and recorded content become StreamItems.

The cleaned capture keeps the documented order working -> waiting_approval ->
working -> idle. An unknown hook and a malformed foreign record add no status.
The statusline keeps fractional percentages and converts epoch seconds to
epoch milliseconds exactly once. Recorded content blocks keep ``tool_use`` and
``text`` kinds, while an unknown record gets the hook fallback.
"""

from __future__ import annotations

import json
from pathlib import Path

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.claude_adapter import (
    CLAUDE_HOOK_STATES,
    FALLBACK_KIND,
    RATE_LIMIT_KIND,
    SOURCE,
    STATUS_KIND,
    TEXT_KIND,
    TOOL_KIND,
    normalize_claude,
)

_TAB = "tab-p09"
_TAB_CLAIMED = "tab-foreign"
_CASES = (
    Path(__file__).resolve().parents[4]
    / ".project"
    / "docs"
    / "plan"
    / "reference"
    / "cli-cases.json"
)
_EXPECTED_STATES = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PermissionRequest": "waiting_approval",
    "Notification": "waiting_input",
    "SubagentStop": "working",
    "Stop": "idle",
    "SessionEnd": "idle",
    "StopFailure": "error",
}


def test_recorded_content_and_unknown_event_keep_their_types() -> None:
    records = (
        {
            "type": "tool_use",
            "id": "toolu_01",
            "name": "Read",
            "input": {"file_path": "/work/README.md"},
        },
        {"type": "text", "text": "Read the README"},
        {"type": "FutureEvent", "future_field": True},
    )
    items = normalize_claude(_TAB, _lines(records))

    assert [item.kind for item in items] == [TOOL_KIND, TEXT_KIND, FALLBACK_KIND]
    assert [item.tab_id for item in items] == [_TAB, _TAB, _TAB]
    assert [item.source for item in items] == [SOURCE, SOURCE, SOURCE]

    tool = _payload(items[0])
    assert tool["name"] == "Read"
    assert tool["id"] == "toolu_01"
    assert tool["input"] == {"file_path": "/work/README.md"}

    text = _payload(items[1])
    assert text["text"] == "Read the README"

    fallback = _payload(items[2])
    assert fallback["event"] == "FutureEvent"
    assert fallback["fallback"] is True
    assert "status" not in fallback


def test_cleaned_capture_then_unknown_hook_keeps_the_status_order() -> None:
    capture = _cleaned_capture()
    unknown = {
        "hook_event_name": "FutureEvent",
        "session_id": "foreign-session",
        "future_field": True,
    }
    items = normalize_claude(_TAB, _lines((*capture, unknown)))

    statuses = [_payload(item)["status"] for item in items if item.kind == STATUS_KIND]
    assert statuses == ["working", "waiting_approval", "working", "idle"]

    permission = next(item for item in items if _payload(item).get("event") == "PermissionRequest")
    permission_payload = _payload(permission)
    assert permission_payload["status"] == "waiting_approval"
    assert permission_payload["tool_name"] == "Read"
    assert permission_payload["tool_input"] == {"file_path": "/work/README.md"}

    fallbacks = [item for item in items if item.kind == FALLBACK_KIND]
    assert len(fallbacks) == 1
    fallback = _payload(fallbacks[0])
    assert fallback["event"] == "FutureEvent"
    assert "status" not in fallback
    assert len(items) == len(capture) + 1


def test_statusline_keeps_fraction_and_converts_seconds_once() -> None:
    statusline = _statusline()
    raw = json.dumps(statusline).encode()
    items = normalize_claude(_TAB, raw)

    assert len(items) == 2
    assert [item.kind for item in items] == [RATE_LIMIT_KIND, RATE_LIMIT_KIND]
    payloads = [_payload(item) for item in items]
    assert [payload["window"] for payload in payloads] == ["five_hour", "seven_day"]
    assert [payload["used_percentage"] for payload in payloads] == [12.5, 43.0]
    assert all(isinstance(payload["used_percentage"], float) for payload in payloads)
    assert [payload["resets_at_epoch_ms"] for payload in payloads] == [
        1793317107000,
        1793784697000,
    ]
    assert [payload["window_kind"] for payload in payloads] == ["5h", "7d"]
    assert normalize_claude(_TAB, raw) == items


def test_foreign_tab_claim_is_ignored_and_malformed_line_does_not_stop() -> None:
    valid = {
        "hook_event_name": "Stop",
        "session_id": "foreign-session",
        "tab_id": _TAB_CLAIMED,
    }
    items = normalize_claude(_TAB, b"{not-json\n" + json.dumps(valid).encode())

    assert len(items) == 1
    item = items[0]
    assert item.tab_id == _TAB
    assert item.source == SOURCE
    assert item.kind == STATUS_KIND
    payload = _payload(item)
    assert payload["status"] == "idle"
    assert payload["event"] == "Stop"


def test_hook_matrix_matches_the_documented_states() -> None:
    assert CLAUDE_HOOK_STATES == _EXPECTED_STATES


def _lines(records: tuple[object, ...]) -> bytes:
    return b"\n".join(json.dumps(record).encode() for record in records)


def _payload(item: StreamItem) -> dict[str, JsonValue]:
    payload = JsonSerializer.loads(item.payload_json)
    assert isinstance(payload, dict)
    return payload


def _cleaned_capture() -> tuple[dict[str, JsonValue], ...]:
    claude = _claude()
    capture = claude["cleaned_capture"]
    assert isinstance(capture, list)
    return tuple(_object(event) for event in capture)


def _statusline() -> dict[str, JsonValue]:
    claude = _claude()
    statusline = claude["statusline"]
    return _object(statusline)


def _claude() -> dict[str, JsonValue]:
    root = JsonSerializer.loads(_CASES.read_text(encoding="utf-8"))
    assert isinstance(root, dict)
    return _object(root["claude"])


def _object(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value
