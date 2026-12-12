from __future__ import annotations

import json
from pathlib import Path

import pytest

from infrastructure.agents.usage_log_dto import UsageCursor, UsageLogKind, UsageSource
from infrastructure.agents.usage_log_reader import read_log
from infrastructure.agents.usage_source_error import UsageSourceError

_CLAUDE = UsageSource(
    kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id="s-1", session_id="ses")
_CODEX = UsageSource(kind=UsageLogKind.CODEX_ROLLOUT, provider_session_id="r-1", session_id="ses")


def _lines(path: Path, *rows: object, tail: str = "") -> None:
    with path.open("a", encoding="utf-8") as stream:
        _ = stream.write("".join(json.dumps(row) + "\n" for row in rows) + tail)


def _claude(
    message_id: str, *, stop: str | None = "end_turn", output: int = 7,
) -> dict[str, object]:
    return {"type": "assistant", "sessionId": "s-1", "timestamp": "2026-12-09T10:00:00Z",
            "message": {"id": message_id, "model": "claude-opus-5-5", "stop_reason": stop,
                        "usage": {"input_tokens": 3, "cache_read_input_tokens": 100,
                                  "cache_creation_input_tokens": 20, "output_tokens": output}}}


def test_claude_message_blocks_count_once_and_unfinished_messages_wait(tmp_path: Path) -> None:
    log = tmp_path / "t.jsonl"
    _lines(log, {"type": "user"}, _claude("m1"), _claude("m1"), _claude("m2", stop=None))

    batch = read_log(_CLAUDE, log, "prj", UsageCursor())

    assert [event.upstream_event_id for event in batch.events] == ["m1"]
    first = batch.events[0]
    assert (first.fresh_input_tokens, first.cache_read_tokens, first.cache_write_tokens,
            first.output_tokens) == (3, 100, 20, 7)
    assert (first.tab_id, first.work_session_id, first.agent_kind, first.source) == (
        "ses", "ses", "claude", "usage_log")
    _lines(log, _claude("m2"))
    second = read_log(_CLAUDE, log, "prj", batch.cursor)
    assert [event.upstream_event_id for event in second.events] == ["m2"]
    assert read_log(_CLAUDE, log, "prj", second.cursor).events == ()


def test_partial_line_is_read_after_it_is_completed(tmp_path: Path) -> None:
    log = tmp_path / "t.jsonl"
    whole = json.dumps(_claude("m1"))
    _lines(log, tail=whole[:20])
    batch = read_log(_CLAUDE, log, "prj", UsageCursor())
    assert (batch.events, batch.cursor.offset) == ((), 0)
    with log.open("a", encoding="utf-8") as stream:
        _ = stream.write(whole[20:] + "\n")
    assert len(read_log(_CLAUDE, log, "prj", batch.cursor).events) == 1


def _count(total: int, last_input: int, cached: int, output: int) -> dict[str, object]:
    return {"type": "event_msg", "timestamp": "2026-12-09T10:00:00Z",
            "payload": {"type": "token_count", "info": {
                "total_token_usage": {"total_tokens": total},
                "last_token_usage": {"input_tokens": last_input, "cached_input_tokens": cached,
                                     "output_tokens": output}}}}


def test_codex_counts_fresh_input_without_cache_and_skips_repeated_totals(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log,
           {"type": "session_meta", "payload": {"id": "r-1", "cwd": "/p"}},
           # A subagent's rollout repeats the metadata of its parent.
           {"type": "session_meta", "payload": {"id": "parent", "cwd": "/p"}},
           {"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
           _count(110, 100, 60, 10))
    first = read_log(_CODEX, log, "prj", UsageCursor())
    _lines(log, _count(110, 100, 60, 10), _count(260, 140, 100, 10),
           {"type": "event_msg", "payload": {"type": "token_count", "info": None}})
    second = read_log(_CODEX, log, "prj", first.cursor)

    events = (*first.events, *second.events)
    assert [event.upstream_event_id for event in events] == ["r-1:1", "r-1:2"]
    assert [(e.fresh_input_tokens, e.cache_read_tokens, e.output_tokens) for e in events] == [
        (40, 60, 10), (40, 100, 10)]
    assert {event.model_name for event in events} == {"gpt-6.1-sol"}
    again = read_log(_CODEX, log, "prj", UsageCursor())
    assert [event.fingerprint for event in again.events] == [e.fingerprint for e in events]
    assert again.cursor == second.cursor


def test_missing_and_replaced_files(tmp_path: Path) -> None:
    log = tmp_path / "t.jsonl"
    with pytest.raises(UsageSourceError) as caught:
        _ = read_log(_CODEX, log, "prj", UsageCursor())
    assert caught.value.missing
    _lines(log, _claude("m1"))
    batch = read_log(_CLAUDE, log, "prj", UsageCursor(offset=1 << 20))
    assert len(batch.events) == 1
