"""D16: one token-usage fact survives replay and stays project/session scoped.

The test uses the real state revision 0006 ledger, the real project writer and
read pool, and the D16 use case over the SQLite telemetry adapter. A repeated
delivery and two concurrent packets share one fingerprint. An independent
event adds exactly one more contribution. A conflicting payload is rejected.
A same upstream id in another provider session gets its own row, not the
first row. A rolled-back insert leaves no fingerprint, so the retry is
accepted.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeGuard, cast

import pytest

from application.use_cases.record_token_usage import (
    RecordTokenUsage,
    TokenUsageEvent,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import QuotaSeverity
from domain.policies.quota_policy import QuotaPolicy
from domain.policies.quota_window_state import QuotaWindowState
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.token_usage_telemetry import (
    SqliteTokenUsageTelemetry,
)

_PROJECT = "prj_d16"
_OTHER_PROJECT = "prj_d16_other"
_NOW_MS = 1_700_000_001_101
_COUNT = "SELECT COUNT(*) FROM token_usage_events"
_ROWS = " ".join(
    (
        "SELECT event_id, event_fingerprint, work_session_id, fresh_input_tokens,",
        "cache_read_tokens FROM token_usage_events ORDER BY recorded_at_epoch_ms, event_id",
    )
)


@dataclass(frozen=True, slots=True)
class _Rig:
    writer: SqliteWriterThread
    reads: SqliteReadPool
    telemetry: SqliteTokenUsageTelemetry
    use_case: RecordTokenUsage


_EVENT = TokenUsageEvent(
    event_id="tok-d16-a1",
    project_id=_PROJECT,
    work_session_id="ses-a",
    tab_id="tab-a",
    agent_kind="codex",
    model_name="gpt-5.2-codex",
    source="hook",
    upstream_event_id="turn-1",
    provider_id="codex",
    provider_session_id="provider-session-a",
    fresh_input_tokens=100,
    cache_read_tokens=25,
    recorded_at_epoch_ms=_NOW_MS,
)
_INDEPENDENT = TokenUsageEvent(
    event_id="tok-d16-b1",
    project_id=_PROJECT,
    work_session_id="ses-b",
    tab_id="tab-b",
    agent_kind="claude",
    model_name="claude-sonnet-4-5",
    source="statusline",
    upstream_event_id="turn-1",
    provider_id="claude",
    provider_session_id="provider-session-b",
    fresh_input_tokens=100,
    cache_read_tokens=25,
    recorded_at_epoch_ms=_NOW_MS + 1,
)
_OTHER_SESSION = TokenUsageEvent(
    event_id="tok-d16-a2",
    project_id=_PROJECT,
    work_session_id="ses-a2",
    tab_id="tab-a2",
    agent_kind="codex",
    model_name="gpt-5.2-codex",
    source="hook",
    upstream_event_id="turn-1",
    provider_id="codex",
    provider_session_id="provider-session-a2",
    fresh_input_tokens=100,
    cache_read_tokens=25,
    recorded_at_epoch_ms=_NOW_MS + 2,
)


@pytest.mark.thread_unsafe
def test_replay_is_one_row_and_one_aggregate(tmp_path: Path) -> None:
    asyncio.run(_replay_is_one_row(tmp_path))


async def _replay_is_one_row(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        first = await rig.use_case.execute(_PROJECT, _EVENT)
        replay = await rig.use_case.execute(
            _PROJECT,
            replace(_EVENT, event_id="tok-d16-a1-replay"),
        )

        assert first.inserted
        assert not replay.inserted
        assert first.fingerprint == replay.fingerprint == _EVENT.fingerprint
        assert first.event_count == replay.event_count == 1
        assert first.fresh_input_tokens == replay.fresh_input_tokens == 100
        assert first.input_tokens == 100
        assert first.cache_read_tokens == replay.cache_read_tokens == 25
        assert first.cache_read_pct == replay.cache_read_pct == 20.0
        assert replay.event_id == _EVENT.event_id
        assert _count(rig.reads) == 1

        # The cache read share is not the use of a subscription window (0.2.24).
        expected = QuotaPolicy().evaluate(
            QuotaWindowState("codex", "5h", None),
            is_leaf_l2_task=False,
        )
        assert first.verdict == expected
        assert first.verdict.severity == QuotaSeverity.UNKNOWN
        assert not first.verdict.should_reroute
        assert first.window == QuotaWindowState("codex", "5h", None)

        # An independent provider event is a second contribution, not a replay.
        independent = await rig.use_case.execute(_PROJECT, _INDEPENDENT)
        assert independent.inserted
        assert independent.event_count == 2
        assert independent.fresh_input_tokens == 200
        assert independent.cache_read_tokens == 50
        assert independent.cache_read_pct == 20.0
        assert _count(rig.reads) == 2
    finally:
        await _close(rig)


@pytest.mark.thread_unsafe
def test_concurrent_packets_with_one_id_commit_once(tmp_path: Path) -> None:
    asyncio.run(_concurrent_packets(tmp_path))


async def _concurrent_packets(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        left = replace(_EVENT, event_id="tok-d16-race-left")
        right = replace(_EVENT, event_id="tok-d16-race-right")
        results = await asyncio.gather(
            rig.use_case.execute(_PROJECT, left),
            rig.use_case.execute(_PROJECT, right),
        )

        assert sorted(result.inserted for result in results) == [False, True]
        assert [result.event_count for result in results] == [1, 1]
        assert [result.fresh_input_tokens for result in results] == [100, 100]
        assert [result.cache_read_pct for result in results] == [20.0, 20.0]
        assert _count(rig.reads) == 1
        rows = _rows(rig.reads)
        assert len(rows) == 1
        assert rows[0][2] == "ses-a"
    finally:
        await _close(rig)


@pytest.mark.thread_unsafe
def test_same_upstream_id_in_another_session_gets_its_own_row(tmp_path: Path) -> None:
    asyncio.run(_same_upstream_other_session(tmp_path))


async def _same_upstream_other_session(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        original = await rig.use_case.execute(_PROJECT, _EVENT)
        foreign_session = await rig.use_case.execute(_PROJECT, _OTHER_SESSION)

        assert original.inserted and foreign_session.inserted
        assert original.fingerprint != foreign_session.fingerprint
        assert foreign_session.event_id != original.event_id
        assert foreign_session.event_count == 2
        assert foreign_session.fresh_input_tokens == 200

        rows = _rows(rig.reads)
        assert len(rows) == 2
        by_fingerprint = {_text(row[1]): row for row in rows}
        assert by_fingerprint[original.fingerprint][2] == "ses-a"
        assert by_fingerprint[foreign_session.fingerprint][2] == "ses-a2"
        assert by_fingerprint[original.fingerprint][0] != foreign_session.event_id
    finally:
        await _close(rig)


@pytest.mark.thread_unsafe
def test_conflicting_payload_is_rejected_without_changing_the_aggregate(
    tmp_path: Path,
) -> None:
    asyncio.run(_conflicting_payload(tmp_path))


async def _conflicting_payload(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        _ = await rig.use_case.execute(_PROJECT, _EVENT)

        with pytest.raises(AconsoleError) as conflict:
            _ = await rig.use_case.execute(
                _PROJECT,
                replace(_EVENT, event_id="tok-d16-conflict", fresh_input_tokens=101),
            )
        assert conflict.value.code == ErrorCode.INVALID_PARAMS
        assert conflict.value.category == ErrorCategory.VALIDATION
        changed = conflict.value.details["fields"]
        assert isinstance(changed, tuple)
        assert "fresh_input_tokens" in changed

        with pytest.raises(AconsoleError) as foreign:
            _ = await rig.use_case.execute(_OTHER_PROJECT, _EVENT)
        assert foreign.value.code == ErrorCode.SCOPE_VIOLATION
        assert foreign.value.category == ErrorCategory.SECURITY

        with pytest.raises(AconsoleError) as negative:
            _ = await rig.use_case.execute(
                _PROJECT,
                replace(
                    _EVENT,
                    event_id="tok-d16-negative",
                    fresh_input_tokens=-1,
                    fingerprint="",
                ),
            )
        assert negative.value.code == ErrorCode.INVALID_PARAMS

        assert _count(rig.reads) == 1
        totals = await rig.telemetry.usage_totals(_PROJECT)
        assert totals.fresh_input_tokens == 100
        assert totals.cache_read_tokens == 25
    finally:
        await _close(rig)


@pytest.mark.thread_unsafe
def test_zero_denominator_returns_the_missing_share(tmp_path: Path) -> None:
    asyncio.run(_zero_denominator(tmp_path))


async def _zero_denominator(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        only_output = TokenUsageEvent(
            event_id="tok-d16-zero",
            project_id=_PROJECT,
            work_session_id="ses-zero",
            tab_id="tab-zero",
            agent_kind="opencode",
            model_name="deepseek-v4.1-flash",
            source="usage_log",
            upstream_event_id="zero-input",
            provider_id="opencode",
            provider_session_id="provider-session-zero",
            fresh_input_tokens=0,
            output_tokens=25,
        )
        result = await rig.use_case.execute(_PROJECT, only_output)

        assert result.inserted
        assert result.cache_read_pct is None
        assert result.verdict.severity == QuotaSeverity.UNKNOWN
        assert result.window.utilization_pct is None
    finally:
        await _close(rig)


@pytest.mark.thread_unsafe
def test_rollback_leaves_the_fingerprint_free_for_the_retry(tmp_path: Path) -> None:
    asyncio.run(_rollback_then_retry(tmp_path))


async def _rollback_then_retry(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        stored = replace(_EVENT, recorded_at_epoch_ms=_NOW_MS)

        def insert_then_fail(connection: sqlite3.Connection) -> None:
            _ = rig.telemetry.write_if_absent(connection, stored.fingerprint, stored)
            raise RuntimeError("forced rollback")

        with pytest.raises(RuntimeError, match="forced rollback"):
            _ = await rig.writer.submit(insert_then_fail)
        assert _count(rig.reads) == 0

        retried = await rig.use_case.execute(_PROJECT, stored)
        assert retried.inserted
        assert retried.event_count == 1
        assert retried.fresh_input_tokens == 100
        assert _count(rig.reads) == 1
    finally:
        await _close(rig)


async def _open(tmp_path: Path) -> _Rig:
    root = tmp_path / "project"
    root.mkdir()
    state_path = root / "state.db"
    _ = await asyncio.to_thread(upgrade, state_path)
    writer = SqliteWriterThread(state_path, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    reads = SqliteReadPool(state_path, size=2, connect=open_project_reader)
    telemetry = SqliteTokenUsageTelemetry(writer, reads)
    use_case = RecordTokenUsage(telemetry, QuotaPolicy())
    return _Rig(writer=writer, reads=reads, telemetry=telemetry, use_case=use_case)


async def _close(rig: _Rig) -> None:
    rig.reads.close()
    await rig.writer.aclose()


def _count(reads: SqliteReadPool) -> int:
    raw = _scalar(reads, _COUNT)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else 0


def _rows(reads: SqliteReadPool) -> list[tuple[object, ...]]:
    with reads.connection() as connection:
        cursor = connection.execute(_ROWS)
        try:
            raw: object = cast(object, cursor.fetchall())
        finally:
            cursor.close()
    if not isinstance(raw, list):
        raise AssertionError("expected a list of rows")
    rows: list[tuple[object, ...]] = []
    for item in cast(list[object], raw):
        if not _is_row(item):
            raise AssertionError("expected a row tuple")
        rows.append(item)
    return rows


def _scalar(reads: SqliteReadPool, sql: str) -> object:
    with reads.connection() as connection:
        cursor = connection.execute(sql)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    if not _is_row(raw) or not raw:
        raise AssertionError("expected one scalar row")
    return raw[0]


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
