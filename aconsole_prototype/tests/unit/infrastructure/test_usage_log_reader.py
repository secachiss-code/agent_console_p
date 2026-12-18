from __future__ import annotations

import json
from pathlib import Path

import msgspec
import pytest

from application.use_cases.token_usage_event import TokenUsageEvent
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
    # The key is the rollout, the generation of the log and where the record's line starts.
    starts = [index for index, line in enumerate(log.read_bytes().split(b"\n"))
              if b"token_count" in line]
    offsets = [sum(len(line) + 1 for line in log.read_bytes().split(b"\n")[:index])
               for index in starts]
    assert [event.upstream_event_id for event in events] == [
        f"r-1:0:{offsets[0]}", f"r-1:0:{offsets[2]}"]
    assert [event.provider_request_key for event in events] == [
        event.upstream_event_id for event in events]
    assert all(event.requests_known for event in events)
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
    # Every event of this source had its key: a shorter file is read again from the start.
    batch = read_log(_CLAUDE, log, "prj", UsageCursor(offset=1 << 20, keyed=True))
    assert len(batch.events) == 1
    assert (batch.cursor.generation, batch.cursor.gap) == (1, "")


def _total(
    inputs: int, cached: int, output: int, *, last: tuple[int, int, int] | None,
) -> dict[str, object]:
    info: dict[str, object] = {"total_token_usage": {
        "input_tokens": inputs, "cached_input_tokens": cached, "output_tokens": output,
        "total_tokens": inputs + output}}
    if last is not None:
        info["last_token_usage"] = {
            "input_tokens": last[0], "cached_input_tokens": last[1], "output_tokens": last[2],
            "total_tokens": last[0] + last[2]}
    return {"type": "event_msg", "payload": {"type": "token_count", "info": info}}


def _last_only(inputs: int, cached: int, output: int) -> dict[str, object]:
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "last_token_usage": {"input_tokens": inputs, "cached_input_tokens": cached,
                             "output_tokens": output}}}}


def _spent(events: tuple[TokenUsageEvent, ...]) -> list[tuple[int, int, int, bool | None]]:
    return [(e.fresh_input_tokens, e.cache_read_tokens, e.output_tokens, e.requests_known)
            for e in events]


def test_codex_without_cumulative_totals_counts_each_request(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, {"type": "turn_context", "payload": {"model": "gpt"}}, _last_only(10, 4, 2),
           # The same record twice in a row is a repeat; after other lines it is a new request.
           _last_only(10, 4, 2), {"type": "response_item", "payload": {"type": "message"}},
           _last_only(10, 4, 2), _last_only(30, 10, 5))
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert _spent(batch.events) == [(6, 4, 2, True), (6, 4, 2, True), (20, 10, 5, True)]


def test_codex_jump_adds_the_confirmed_difference_and_reset_starts_a_series(
    tmp_path: Path,
) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, _total(10, 4, 2, last=(10, 4, 2)),
           # Requests between these records were not written: 90 input, 30 cached, 8 output.
           _total(100, 34, 10, last=(20, 10, 3)),
           _total(100, 34, 10, last=(20, 10, 3)),
           # The counters went down: a new series begins with its last request.
           _total(7, 1, 1, last=(7, 1, 1)), _total(17, 5, 3, last=(10, 4, 2)))
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert _spent(batch.events) == [
        (6, 4, 2, True), (60, 30, 8, False), (6, 1, 1, True), (6, 4, 2, True)]


def test_codex_rewrite_and_replacement_leave_a_gap_instead_of_recounting(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, _total(10, 4, 2, last=(10, 4, 2)))
    first = read_log(_CODEX, log, "prj", UsageCursor())
    assert len(first.events) == 1
    # Another file at the same path, larger than the saved position.
    replacement = tmp_path / "new.jsonl"
    _lines(replacement, {"type": "session_meta", "payload": {"id": "x" * 400}},
           _total(50, 4, 2, last=(50, 4, 2)))
    _ = replacement.replace(log)
    second = read_log(_CODEX, log, "prj", first.cursor)
    assert second.events == ()
    assert second.cursor.generation == 1
    assert "replaced" in second.cursor.gap
    assert second.cursor.offset == log.stat().st_size
    # New usage after the gap is counted under the new generation.
    _lines(log, _total(60, 8, 4, last=(10, 4, 2)))
    third = read_log(_CODEX, log, "prj", second.cursor)
    assert _spent(third.events) == [(6, 4, 2, True)]
    assert third.events[0].upstream_event_id.startswith("r-1:1:")
    assert third.cursor.gap == second.cursor.gap
    # A truncated file is a gap too.
    _ = log.write_bytes(b"")
    assert "truncated" in read_log(_CODEX, log, "prj", third.cursor).cursor.gap


def test_continued_file_keeps_its_generation(tmp_path: Path) -> None:
    log = tmp_path / "t.jsonl"
    _lines(log, _claude("m1"))
    first = read_log(_CLAUDE, log, "prj", UsageCursor())
    assert first.cursor.keyed and first.cursor.tail
    assert first.events[0].provider_request_key == "s-1:m1"
    _lines(log, _claude("m2"))
    second = read_log(_CLAUDE, log, "prj", first.cursor)
    assert [e.upstream_event_id for e in second.events] == ["m2"]
    assert (second.cursor.generation, second.cursor.gap) == (0, "")
    # The bytes before the position changed: a rewritten transcript is read again.
    _ = log.write_text(log.read_text().replace("claude-opus-5-5", "claude-opus-5-6"))
    third = read_log(_CLAUDE, log, "prj", second.cursor)
    assert [e.upstream_event_id for e in third.events] == ["m1", "m2"]
    assert third.cursor.generation == 1
    # A position saved before 0.2.24 does not know its keys: the same change is a gap.
    legacy = msgspec.structs.replace(second.cursor, keyed=False)
    assert read_log(_CLAUDE, log, "prj", legacy).events == ()


def test_codex_reads_quota_even_when_token_record_has_no_info(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, {"type": "event_msg", "timestamp": "2026-12-09T10:00:00Z",
                 "payload": {"type": "token_count", "info": None, "rate_limits": {
                     "limit_id": "codex",
                     "primary": {"used_percent": 12.5, "window_minutes": 300,
                                 "resets_at": 1796890000},
                     "secondary": {"used_percent": -1, "window_minutes": 10080,
                                   "resets_at": 1796890000}}}})
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert not batch.events
    assert len(batch.quota) == 1
    _, windows = batch.quota[0]
    assert [(w.label, w.used_percent, w.resets_at) for w in windows] == [
        ("5h", 12.5, 1796890000)]
    assert not read_log(_CODEX, log, "prj", batch.cursor).quota
