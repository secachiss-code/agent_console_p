"""0.2.27: Codex canonical records, cache observations and revision 0023 diagnostics."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import msgspec
import pytest

from application.use_cases.cache_miss_cause import cause, gap_bucket, lost
from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.usage_log_dto import UsageCursor, UsageLogKind, UsageSource
from infrastructure.agents.usage_log_reader import read_log
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.usage_source_store import bind_source, save_batch

pytestmark = pytest.mark.thread_unsafe

_CODEX = UsageSource(kind=UsageLogKind.CODEX_ROLLOUT, provider_session_id="r-1", session_id="ses")
_CLAUDE = UsageSource(
    kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id="s-1", session_id="ses")


def _lines(path: Path, *rows: object) -> None:
    with path.open("a", encoding="utf-8") as stream:
        _ = stream.write("".join(json.dumps(row) + "\n" for row in rows))


def _usage(inputs: int, cached: int, output: int) -> dict[str, int]:
    return {"input_tokens": inputs, "cached_input_tokens": cached, "output_tokens": output,
            "total_tokens": inputs + output}


def _record(response: str, last: tuple[int, int, int], total: tuple[int, int, int],
            minute: int = 0) -> dict[str, object]:
    return {"type": "event_msg", "timestamp": f"2026-12-18T10:{minute:02d}:00Z",
            "payload": {"type": "token_usage_record", "response_id": response,
                        "thread_id": "r-1", "model": "gpt-6.2-sol", "usage": _usage(*last),
                        "thread_token_usage": _usage(*total)}}


def _snapshot(last: tuple[int, int, int], total: tuple[int, int, int],
              minute: int = 0) -> dict[str, object]:
    return {"type": "event_msg", "timestamp": f"2026-12-18T10:{minute:02d}:00Z",
            "payload": {"type": "token_count", "info": {
                "last_token_usage": _usage(*last), "total_token_usage": _usage(*total)}}}


def _spent(
    batch_events: tuple[TokenUsageEvent, ...],
) -> list[tuple[str | None, int, int, int]]:
    return [(e.provider_request_key, e.fresh_input_tokens, e.cache_read_tokens, e.output_tokens)
            for e in batch_events]


def test_canonical_record_is_the_fact_and_its_snapshot_confirms_it(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, _record("resp_1", (100, 60, 10), (100, 60, 10)))
    first = read_log(_CODEX, log, "prj", UsageCursor())
    # The cursor stops between the record and its snapshot: the snapshot adds nothing later.
    _lines(log, _snapshot((100, 60, 10), (100, 60, 10)),
           _record("resp_2", (50, 40, 5), (150, 100, 15)),
           _snapshot((50, 40, 5), (150, 100, 15)))
    second = read_log(_CODEX, log, "prj", first.cursor)
    events = (*first.events, *second.events)
    assert _spent(events) == [("response:resp_1", 40, 60, 10), ("response:resp_2", 10, 40, 5)]
    assert all(e.requests_known for e in events)
    assert {e.model_name for e in events} == {"gpt-6.2-sol"}
    assert second.cursor.canonical and second.cursor.pending is None
    # Read from the start again: the same keys, nothing new.
    again = read_log(_CODEX, log, "prj", UsageCursor())
    assert _spent(again.events) == _spent(events)


def test_snapshot_without_its_record_is_counted_at_once(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    # R1, then a request that only a snapshot shows, then R3: three requests, none lost.
    _lines(log, _record("resp_1", (100, 60, 10), (100, 60, 10)),
           _snapshot((30, 20, 3), (130, 80, 13)))
    first = read_log(_CODEX, log, "prj", UsageCursor())
    assert len(first.events) == 2 and first.cursor.pending is None
    assert (first.events[1].provider_request_key or "").startswith("r-1:0:")
    _lines(log, _record("resp_3", (10, 5, 1), (140, 85, 14)),
           _snapshot((10, 5, 1), (140, 85, 14)))
    second = read_log(_CODEX, log, "prj", first.cursor)
    assert _spent(second.events) == [("response:resp_3", 5, 5, 1)]
    events = (*first.events, *second.events)
    assert sum(e.fresh_input_tokens + e.cache_read_tokens for e in events) == 140


def test_snapshots_ahead_of_records_are_not_counted_twice(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, _snapshot((100, 60, 10), (100, 60, 10)), _snapshot((20, 10, 2), (120, 70, 12)),
           _record("resp_1", (100, 60, 10), (100, 60, 10)),
           _record("resp_2", (20, 10, 2), (120, 70, 12)),
           _record("resp_3", (5, 0, 1), (125, 70, 13)))
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert [e.cache_read_tokens for e in batch.events] == [60, 10, 0]
    assert batch.events[2].provider_request_key == "response:resp_3"


def test_a_position_of_0227_counts_its_held_snapshot_once(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, _record("resp_1", (100, 60, 10), (100, 60, 10)))
    first = read_log(_CODEX, log, "prj", UsageCursor())
    held = msgspec.structs.replace(first.cursor, pending={
        "key": "r-1:0:999", "last": _usage(30, 20, 3), "total": _usage(130, 80, 13), "at": 0},
        last_total=dict(_usage(130, 80, 13)))
    _lines(log, _record("resp_3", (10, 5, 1), (140, 85, 14)))
    second = read_log(_CODEX, log, "prj", held)
    assert [e.provider_request_key for e in second.events] == ["r-1:0:999", "response:resp_3"]
    assert second.cursor.pending is None


def test_another_thread_starts_its_own_total(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    other = _record("resp_9", (40, 0, 4), (40, 0, 4))
    payload = other["payload"]
    assert isinstance(payload, dict)
    payload["thread_id"] = "r-2"
    _lines(log, _record("resp_1", (100, 60, 10), (100, 60, 10)), other)
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert [e.provider_request_key for e in batch.events] == ["response:resp_1", "response:resp_9"]


def test_the_first_session_meta_is_not_a_resume(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, {"type": "session_meta", "payload": {"id": "r-1"}},
           _snapshot((100, 0, 1), (100, 0, 1)))
    first = read_log(_CODEX, log, "prj", UsageCursor())
    assert [o.flags for o in first.observations] == [()]
    _lines(log, {"type": "session_meta", "payload": {"id": "r-1"}},
           _snapshot((100, 0, 1), (200, 0, 2)))
    second = read_log(_CODEX, log, "prj", first.cursor)
    assert [o.flags for o in second.observations] == [("resumed",)]


def test_cache_write_is_taken_out_of_fresh_input_and_bad_counters_are_marked(
    tmp_path: Path,
) -> None:
    log = tmp_path / "rollout.jsonl"
    good = _record("resp_1", (100, 60, 10), (100, 60, 10))
    payload = good["payload"]
    assert isinstance(payload, dict)
    payload["usage"] = {**_usage(100, 60, 10), "cache_write_input_tokens": 30}
    bad = _record("resp_2", (10, 60, 1), (110, 120, 11))
    _lines(log, good, bad)
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert [(e.fresh_input_tokens, e.cache_write_tokens) for e in batch.events] == [
        (10, 30), (0, 0)]
    assert [o.coverage for o in batch.observations] == ["complete", "inconsistent"]


def test_codex_flags_reach_the_next_request(tmp_path: Path) -> None:
    log = tmp_path / "rollout.jsonl"
    _lines(log, {"type": "turn_context", "payload": {"model": "gpt", "effort": "high"}},
           _record("resp_1", (100, 0, 1), (100, 0, 1)),
           {"type": "turn_context", "payload": {"model": "gpt", "effort": "low"}},
           {"type": "response_item", "payload": {"type": "additional_tools"}},
           {"type": "compacted", "payload": {}},
           _record("resp_2", (100, 0, 1), (200, 0, 2)))
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    assert [o.flags for o in batch.observations] == [
        (), ("effort_changed", "tools_changed", "compacted")]
    assert batch.observations[1].effort == "low"


def test_claude_splits_the_cache_write_by_lifetime(tmp_path: Path) -> None:
    log = tmp_path / "t.jsonl"
    _lines(log, {"type": "system", "subtype": "compact_boundary"}, {
        "type": "assistant", "sessionId": "s-1", "timestamp": "2026-12-18T10:00:00Z",
        "message": {"id": "m1", "model": "claude-opus-5-5", "stop_reason": "end_turn",
                    "usage": {"input_tokens": 3, "cache_read_input_tokens": 0,
                              "cache_creation_input_tokens": 2000, "output_tokens": 5,
                              "cache_creation": {"ephemeral_5m_input_tokens": 0,
                                                 "ephemeral_1h_input_tokens": 2000}}}})
    batch = read_log(_CLAUDE, log, "prj", UsageCursor())
    (seen,) = batch.observations
    assert (seen.request_key, seen.write_5m, seen.write_1h, seen.flags, seen.coverage) == (
        "s-1:m1", 0, 2000, ("compacted",), "complete")


def test_diagnostics_rows_follow_the_ledger(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    upgrade(path)
    log = tmp_path / "rollout.jsonl"
    _lines(log, {"type": "turn_context", "payload": {"model": "gpt-6.2-sol"}},
           _record("resp_1", (5000, 0, 10), (5000, 0, 10), minute=0),
           _record("resp_2", (5100, 5000, 10), (10100, 5000, 20), minute=1),
           # 50 minutes later most of the cache is gone.
           _record("resp_3", (5200, 100, 10), (15300, 5100, 30), minute=51))
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        bind_source(connection, _CODEX)
        assert save_batch(connection, "prj", _CODEX, batch, complete=False) == 3
        # Saving the same batch again adds no usage and no diagnostics.
        assert save_batch(connection, "prj", _CODEX, batch, complete=False) == 0
        rows = connection.execute(
            """SELECT provider_request_key, gap_ms, cause_code, cause_origin, metric_source
            FROM cache_request_diagnostics ORDER BY observed_at_ms""").fetchall()
        linked: object = connection.execute(  # pyright: ignore[reportAny]
            """SELECT COUNT(*) FROM cache_request_diagnostics d JOIN token_usage_events e
            ON e.event_id = d.event_id""").fetchone()
    assert rows == [
        ("response:resp_1", None, "first_request", "inferred", "codex_record"),
        ("response:resp_2", 60_000, "hit", "observed", "codex_record"),
        ("response:resp_3", 50 * 60_000, "ttl_expired", "inferred", "codex_record")]
    assert linked == (3,)


def test_a_request_without_time_is_no_first_and_an_unknown_model_no_change(
    tmp_path: Path,
) -> None:
    path = tmp_path / "state.db"
    upgrade(path)
    log = tmp_path / "rollout.jsonl"
    untimed = _record("resp_2", (5100, 5000, 10), (10100, 5000, 20))
    del untimed["timestamp"]
    early = _record("resp_1", (5000, 0, 10), (5000, 0, 10))
    payload = early["payload"]
    assert isinstance(payload, dict)
    del payload["model"]  # Codex wrote no model before the first turn_context.
    _lines(log, early, {"type": "turn_context", "payload": {"model": "gpt-6.2-sol"}}, untimed)
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        bind_source(connection, _CODEX)
        assert save_batch(connection, "prj", _CODEX, batch, complete=False) == 2
        rows = connection.execute(
            """SELECT provider_request_key, comparison_ref, model_changed
            FROM cache_request_diagnostics ORDER BY provider_request_key""").fetchall()
        assert save_batch(connection, "prj", _CODEX, batch, complete=False,
                          diagnostics=False) == 0
    assert rows == [("response:resp_1", None, 0), ("response:resp_2", "response:resp_1", 0)]


def test_diagnostics_off_keeps_the_ledger_only(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    upgrade(path)
    log = tmp_path / "rollout.jsonl"
    _lines(log, _record("resp_1", (5000, 0, 10), (5000, 0, 10)))
    batch = read_log(_CODEX, log, "prj", UsageCursor())
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        bind_source(connection, _CODEX)
        assert save_batch(connection, "prj", _CODEX, batch, complete=False,
                          diagnostics=False) == 1
        found: object = connection.execute(  # pyright: ignore[reportAny]
            "SELECT COUNT(*) FROM cache_request_diagnostics").fetchone()
    assert found == (0,)


def test_cause_order_and_gap_buckets() -> None:
    assert not lost(10, 0, 0)
    assert cause("claude", fresh=2000, write=0, read=0, flags=("compacted", "model_changed"),
                 gap_ms=10, first=False, ttl=300_000).code == "model_changed"
    assert cause("claude", fresh=2000, write=0, read=0, flags=(), gap_ms=10, first=False,
                 ttl=300_000).origin == "unknown"
    assert cause("claude", fresh=2000, write=0, read=0, flags=(), gap_ms=10, first=False,
                 ttl=300_000, provider="tools_changed").origin == "provider"
    assert [gap_bucket(value) for value in (None, 1, 61_000, 400_000, 2_000_000, 9_000_000)] == [
        "first", "lt_1m", "1_5m", "5_30m", "30_120m", "gt_2h"]
