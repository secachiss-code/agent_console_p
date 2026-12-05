"""P10: Codex rollout events become ordered, tab-bound StreamItems.

The recorded rollout keeps its line order: two rate windows from the first
``token_count``, one from the second, then the command completion with a
structured integer exit code. Both ``used_percent`` and ``used_percentage``
are accepted for windows 300 and 10080, while a malformed window never hides
a valid sibling. A partial JSONL line produces nothing, a Unicode cut survives
the byte split, and a rotated file is read without replaying the old lines.
"""

from __future__ import annotations

import json
from pathlib import Path

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.codex_adapter import (
    COMMAND_END_KIND,
    EXEC_COMMAND_END_EVENT,
    RATE_LIMIT_KIND,
    SOURCE,
    CodexRolloutAdapter,
    RolloutEvent,
    normalize_codex,
)
from infrastructure.agents.codex_rollout_tail import LineLimit
from infrastructure.pty.stream_normalizer import LIMIT_KIND, OVERFLOW_DROP

_TAB = "tab-p10"
_CASES = (
    Path(__file__).resolve().parents[4]
    / ".project"
    / "docs"
    / "plan"
    / "reference"
    / "cli-cases.json"
)


def test_recorded_rollout_keeps_order_and_structures_exit_code() -> None:
    items = tuple(
        item for line in _rollout_lines() for item in normalize_codex(_TAB, RolloutEvent(line=line))
    )

    assert [item.kind for item in items] == [
        RATE_LIMIT_KIND,
        RATE_LIMIT_KIND,
        RATE_LIMIT_KIND,
        COMMAND_END_KIND,
    ]
    assert [item.tab_id for item in items] == [_TAB] * 4
    assert [item.source for item in items] == [SOURCE] * 4

    windows = [_payload(item) for item in items[:-1]]
    assert [window["used_percentage"] for window in windows] == [91.0, 43.0, 12.5]
    assert all(isinstance(window["used_percentage"], float) for window in windows)
    assert [window["window_minutes"] for window in windows] == [300, 10080, 300]
    assert [window["window_kind"] for window in windows] == ["5h", "7d", "5h"]
    assert [window["window"] for window in windows] == ["primary", "secondary", "primary"]
    assert [window["resets_at"] for window in windows] == [
        1793317107,
        1793784697,
        1793317107,
    ]
    assert [window["resets_at_epoch_ms"] for window in windows] == [
        1793317107000,
        1793784697000,
        1793317107000,
    ]

    command = _payload(items[-1])
    assert command["type"] == EXEC_COMMAND_END_EVENT
    assert command["exit_code"] == 7
    assert type(command["exit_code"]) is int


def test_both_window_forms_and_malformed_quotas() -> None:
    both = _event(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {
                        "used_percent": 12.5,
                        "window_minutes": 300,
                        "resets_at": 1793317107,
                    },
                    "secondary": {
                        "used_percentage": 43.0,
                        "window_minutes": 10080,
                        "resets_at": 1793784697,
                    },
                },
            },
        }
    )
    payloads = [_payload(item) for item in normalize_codex(_TAB, both)]
    assert [payload["used_percentage"] for payload in payloads] == [12.5, 43.0]
    assert [payload["window_kind"] for payload in payloads] == ["5h", "7d"]

    bad_primary = _event(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {
                        "used_percent": "bad",
                        "window_minutes": 300,
                        "resets_at": 1793317107,
                    },
                    "secondary": {
                        "used_percentage": 20.5,
                        "window_minutes": 10080,
                        "resets_at": 3,
                    },
                },
            },
        }
    )
    (sibling,) = normalize_codex(_TAB, bad_primary)
    assert _payload(sibling)["used_percentage"] == 20.5
    assert _payload(sibling)["window_minutes"] == 10080

    bad_windows: tuple[JsonValue, ...] = (
        {
            "used_percent": True,
            "window_minutes": 300,
            "resets_at": 1793317107,
        },
        {"used_percentage": 10.0, "window_minutes": 60, "resets_at": 3},
        {"used_percentage": 10.0, "window_minutes": 10080},
        {"used_percentage": 10.0, "window_minutes": 300, "resets_at": "bad"},
        {"used_percentage": 10.0, "window_minutes": True, "resets_at": 3},
    )
    for window in bad_windows:
        invalid = _event(
            {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {"primary": window},
                },
            }
        )
        assert normalize_codex(_TAB, invalid) == ()

    bad_codes: tuple[JsonValue, ...] = ("7", True, None, 7.5)
    for exit_code in bad_codes:
        invalid = _event(
            {
                "type": "event_msg",
                "payload": {"type": EXEC_COMMAND_END_EVENT, "exit_code": exit_code},
            }
        )
        assert normalize_codex(_TAB, invalid) == ()

    zero = _event(
        {
            "type": "event_msg",
            "payload": {"type": EXEC_COMMAND_END_EVENT, "exit_code": 0},
        }
    )
    (done,) = normalize_codex(_TAB, zero)
    assert _payload(done)["exit_code"] == 0


def test_incomplete_and_foreign_lines_emit_nothing() -> None:
    complete = _line(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {
                        "used_percent": 1.0,
                        "window_minutes": 300,
                        "resets_at": 1793317107,
                    }
                },
            },
        }
    )
    foreign = _line({"type": "session_meta", "payload": {"id": "codex-example"}})
    unknown = _line({"type": "event_msg", "payload": {"type": "agent_message", "text": "hello"}})
    for raw in (complete[: len(complete) // 2], foreign, unknown, b"{not-json", b""):
        assert normalize_codex(_TAB, RolloutEvent(line=raw)) == ()

    limit = LineLimit(kind=LIMIT_KIND, max_line=32, reason=OVERFLOW_DROP)
    (diagnostic,) = normalize_codex(_TAB, limit)
    assert diagnostic.kind == LIMIT_KIND
    assert _payload(diagnostic) == {"max_line": 32, "reason": OVERFLOW_DROP}


def test_unicode_cut_then_rotation_does_not_replay(tmp_path: Path) -> None:
    first_line = _line(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "note": "Привет",
                "rate_limits": {
                    "primary": {
                        "used_percent": 12.5,
                        "window_minutes": 300,
                        "resets_at": 1793317107,
                    },
                    "secondary": {
                        "used_percentage": 43.0,
                        "window_minutes": 10080,
                        "resets_at": 1793784697,
                    },
                },
            },
        }
    )
    second_line = _line(
        {
            "type": "event_msg",
            "payload": {
                "type": EXEC_COMMAND_END_EVENT,
                "command": "echo Привет",
                "exit_code": 7,
            },
        }
    )
    cut = second_line.index("Привет".encode()) + 1
    first = tmp_path / "rollout-1.jsonl"
    _ = first.write_bytes(first_line + b"\n" + second_line[:cut])

    adapter = CodexRolloutAdapter(max_line=4096)
    opened = adapter.read(_TAB, first)
    assert [item.kind for item in opened] == [RATE_LIMIT_KIND, RATE_LIMIT_KIND]
    assert adapter.tail == second_line[:cut]
    assert adapter.read(_TAB, first) == ()
    assert adapter.tail == second_line[:cut]

    with first.open("ab") as handle:
        _ = handle.write(second_line[cut:] + b"\n")
    finished = adapter.read(_TAB, first)
    assert [item.kind for item in finished] == [COMMAND_END_KIND]
    payload = _payload(finished[0])
    assert payload["exit_code"] == 7
    assert payload["command"] == "echo Привет"
    assert adapter.tail == b""

    rotated_line = _line(
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {
                        "used_percentage": 1.0,
                        "window_minutes": 300,
                        "resets_at": 1793317200,
                    }
                },
            },
        }
    )
    second = tmp_path / "rollout-2.jsonl"
    _ = second.write_bytes(rotated_line + b"\n")
    rotated = adapter.read(_TAB, second)
    assert [item.kind for item in rotated] == [RATE_LIMIT_KIND]
    assert _payload(rotated[0])["used_percentage"] == 1.0
    assert adapter.read(_TAB, second) == ()


def _event(body: dict[str, JsonValue]) -> RolloutEvent:
    return RolloutEvent(line=body)


def _line(body: dict[str, JsonValue]) -> bytes:
    return json.dumps(body, ensure_ascii=False).encode()


def _payload(item: StreamItem) -> dict[str, JsonValue]:
    payload = JsonSerializer.loads(item.payload_json)
    assert isinstance(payload, dict)
    return payload


def _rollout_lines() -> tuple[dict[str, JsonValue], ...]:
    root = JsonSerializer.loads(_CASES.read_text(encoding="utf-8"))
    assert isinstance(root, dict)
    codex = root["codex"]
    assert isinstance(codex, dict)
    lines = codex["rollout_lines"]
    assert isinstance(lines, list)
    return tuple(_object(line) for line in lines)


def _object(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value
