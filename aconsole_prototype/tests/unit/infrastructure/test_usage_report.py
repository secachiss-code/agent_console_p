"""One report builder: snapshot reads, local days, closed old databases (0.2.24)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import msgspec
import pytest

from application.use_cases.usage_price import estimate_cost
from application.use_cases.usage_report_builder import build_report
from application.use_cases.usage_report_dto import UsageQuery, UsageSlot
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.project_connection import open_project_reader
from infrastructure.persistence.usage_report_reads import (
    _snapshot,  # pyright: ignore[reportPrivateUsage]
    read_project_usage,
    read_usage_events,
)
from infrastructure.persistence.visible_projects_dto import VisibleProject
from infrastructure.persistence.visible_projects_reads import all_usage

pytestmark = pytest.mark.thread_unsafe

_NEW = """INSERT INTO token_usage_events (event_id, event_fingerprint, project_id, work_session_id,
    tab_id, agent_kind, model_name, source, fresh_input_tokens, cache_read_tokens,
    output_tokens, recorded_at_epoch_ms, requests_known)
    VALUES (?, ?, ?, ?, 't', ?, 'm', 'usage_log', ?, ?, ?, ?, ?)"""
_OLD = """INSERT INTO token_usage_events (event_id, event_fingerprint, project_id, work_session_id,
    tab_id, agent_kind, model_name, source, fresh_input_tokens, output_tokens,
    recorded_at_epoch_ms) VALUES (?, ?, ?, 's', 't', 'codex', 'm', 'usage_log', ?, 0, ?)"""
_MOSCOW = ZoneInfo("Europe/Moscow")


def _ms(text: str, zone: ZoneInfo) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=zone).timestamp() * 1000)


def _db(path: Path, revision: str = "head") -> sqlite3.Connection:
    upgrade(path, revision)
    return sqlite3.connect(path, isolation_level=None)


def _rows(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list)
    return [row for row in value if isinstance(row, dict)]  # pyright: ignore[reportUnknownVariableType]


def _query(zone: ZoneInfo, start: str, end: str, **more: object) -> UsageQuery:
    return UsageQuery(tz=zone, start=date.fromisoformat(start), end=date.fromisoformat(end),
                      **more)  # pyright: ignore[reportArgumentType]


def test_local_days_and_the_exclusive_end(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with closing(_db(path)) as connection:
        for ident, moment, known in (
                # 23:30 in Moscow is still the 1st there, though it is the 1st in UTC too.
                ("a", "2026-12-01T23:30:00", 1),
                # 00:10 on the 2nd in Moscow is the 1st in UTC.
                ("b", "2026-12-02T00:10:00", 0),
                # Exactly the exclusive end: not in the period.
                ("c", "2026-12-03T00:00:00", 1)):
            connection.execute(_NEW, (ident, ident, "p", "s", "claude", 10, 5, 1,
                                      _ms(moment, _MOSCOW), known)).close()
        connection.execute(
            "UPDATE token_usage_events SET cost_usd_est = 0.125 WHERE event_id = 'a'").close()
        query = _query(_MOSCOW, "2026-12-01", "2026-12-03")
        with closing(open_project_reader(path)) as reader:
            part = read_project_usage(reader, "p", query)
    report = build_report((part,), query, scope="project")
    series = _rows(report["series"])
    assert [(row["key"], row["events"]) for row in series] == [("2026-12-01", 1), ("2026-12-02", 1)]
    summary = report["summary"]
    assert isinstance(summary, dict)
    assert (summary["events"], summary["requests"], summary["requests_incomplete"]) == (2, 1, True)
    assert (summary["new"], summary["full"]) == (22, 32)
    assert series[0]["cost_usd_est"] == 0.125
    assert series[1]["cost_usd_est"] is None
    assert summary["cost_usd_est"] is None
    assert report["tz"] == "Europe/Moscow"
    # A day of a zone with a clock change still ends at the next local midnight.
    berlin = _query(ZoneInfo("Europe/Berlin"), "2026-10-25", "2026-10-26")
    assert berlin.end_ms - berlin.start_ms == 25 * 3600 * 1000


def test_one_report_is_one_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with closing(_db(path)) as writer:
        writer.execute(_NEW, ("a", "a", "p", "s", "claude", 1, 0, 1, 1_000, 1)).close()

        def read_twice(reader: sqlite3.Connection) -> tuple[object, object]:
            first: tuple[object] = reader.execute(  # pyright: ignore[reportAny]
                "SELECT count(*) FROM token_usage_events").fetchone()
            writer.execute(_NEW, ("b", "b", "p", "s", "claude", 1, 0, 1, 2_000, 1)).close()
            second: tuple[object] = reader.execute(  # pyright: ignore[reportAny]
                "SELECT count(*) FROM token_usage_events").fetchone()
            return first[0], second[0]

        with closing(open_project_reader(path)) as reader:
            assert _snapshot(reader, lambda: read_twice(reader)) == (1, 1)
            assert not reader.in_transaction
            with pytest.raises(ZeroDivisionError):
                _ = _snapshot(reader, lambda: 1 // 0)
            assert not reader.in_transaction


def test_all_reads_a_closed_0018_database_and_names_a_broken_one(tmp_path: Path) -> None:
    new, old, broken = tmp_path / "new.db", tmp_path / "old.db", tmp_path / "broken.db"
    with closing(_db(new)) as connection:
        connection.execute(_NEW, ("a", "a", "pn", "s", "claude", 10, 0, 0, 5_000_000, 1)).close()
    with closing(_db(old, "0018")) as connection:
        connection.execute(_OLD, ("b", "b", "po", 7, 6_000_000)).close()
    _ = broken.write_bytes(b"not a database" * 100)
    projects = (VisibleProject("pn", "New", "/n", new), VisibleProject("po", "Old", "/o", old),
                VisibleProject("pb", "Broken", "/b", broken))
    query = _query(ZoneInfo("UTC"), "1970-01-01", "1970-01-02")
    found, missing = all_usage(projects, query)
    with closing(sqlite3.connect(old)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0018",)
    report = build_report(found, query, scope="all",
                          missing=((item.project_id, item.reason) for item in missing))
    summary, coverage = report["summary"], report["coverage"]
    assert isinstance(summary, dict) and isinstance(coverage, dict)
    assert (summary["new"], summary["requests"], summary["requests_incomplete"]) == (17, 1, True)
    assert coverage["state"] == "partial"
    assert coverage["missing_projects"] == [{"project_id": "pb", "reason": "database unavailable"}]
    breakdown = msgspec.convert(report["breakdown"], dict[str, object])
    projects = _rows(breakdown["project"])
    assert [row["id"] for row in projects] == ["pn", "po"]


def test_events_page_by_time_and_filter(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with closing(_db(path)) as connection:
        for number in range(5):
            connection.execute(_NEW, (f"e{number}", f"e{number}", "p", None if number == 0 else "s",
                                      "codex" if number % 2 else "claude", 1, 0, 1,
                                      1_000 * (number + 1), 1)).close()
    query = _query(ZoneInfo("UTC"), "1970-01-01", "1970-01-02")
    with closing(open_project_reader(path)) as reader:
        first, _ = read_usage_events(reader, "p", query, before=None, limit=2)
        assert [row["event_id"] for row in first] == ["e4", "e3"]
        last = first[-1]
        following, _ = read_usage_events(
            reader, "p", query, before=(int(str(last["at_ms"])), str(last["event_id"])), limit=9)
        assert [row["event_id"] for row in following] == ["e2", "e1", "e0"]
        only, _ = read_usage_events(
            reader, "p", _query(ZoneInfo("UTC"), "1970-01-01", "1970-01-02", agents=("claude",)),
            before=None, limit=9)
        assert [row["event_id"] for row in only] == ["e4", "e2", "e0"]


def test_plan_usage_preserves_attempt_and_unbound_spend(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with closing(_db(path)) as writer:
        writer.execute("""INSERT INTO plan_topologies
            (plan_id, project_id, title, phase, created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('plan', 'p', 'Plan title', 'draft', 0, 0)""").close()
        writer.execute("""INSERT INTO plan_nodes (node_id, plan_id, node_key, level, title,
            status, created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('node', 'plan', 'N1', 1, 'Node title', 'pending', 0, 0)""").close()
        for ident in ("a", "b", "c"):
            writer.execute(_NEW, (ident, ident, "p", "s", "codex", 10, 5, 1, 1_000, 1)).close()
        writer.execute("""UPDATE token_usage_events SET plan_id = 'plan', plan_node_id = 'node',
                       attempt_no = 1 WHERE event_id = 'a'""").close()
        writer.execute("""UPDATE token_usage_events SET plan_id = 'plan', plan_node_id = 'node',
                       attempt_no = 2 WHERE event_id = 'b'""").close()
    query = _query(ZoneInfo("UTC"), "1970-01-01", "1970-01-02")
    with closing(open_project_reader(path)) as reader:
        part = read_project_usage(reader, "p", query)
        events, _ = read_usage_events(reader, "p", query, before=None, limit=10)
    report = build_report((part,), query, scope="project")
    groups = _rows(report["plan_usage"])
    assert {(row["plan_node_id"], row["attempt_no"], row["full"]) for row in groups} == {
        ("node", 1, 16), ("node", 2, 16), (None, None, 16)}
    assert {row["attempt_no"] for row in events} == {None, 1, 2}
    assert {row["node_title"] for row in groups} == {None, "N1 · Node title"}
    assert {row["plan_title"] for row in groups} == {None, "Plan title"}


def test_standard_api_equivalent_keeps_unknown_models_unknown() -> None:
    slot = UsageSlot(0, "s", "codex", "gpt-6.3-astra", 1, 1, 0,
                     1_000_000, 0, 1_000_000, 1_000_000)
    assert estimate_cost(slot) == pytest.approx(48.4)
    unknown = UsageSlot(0, "s", "codex", "unknown", 1, 1, 0, 10, 0, 0, 10)
    assert estimate_cost(unknown) is None
