"""Revision 0021: a provider request is saved once, whichever session reads it (0.2.24)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.usage_fact import usage_event
from infrastructure.agents.usage_log_dto import UsageBatch, UsageCursor, UsageLogKind, UsageSource
from infrastructure.persistence.migrations.state.upgrade import upgrade
from infrastructure.persistence.usage_source_store import bind_source, find_source, save_batch

pytestmark = pytest.mark.thread_unsafe


def _source(session: str) -> UsageSource:
    return UsageSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id="p-1",
                       session_id=session)


def _event(session: str, output: int) -> TokenUsageEvent:
    return usage_event(_source(session), "prj", "opus", upstream="m1", provider_session="p-1",
                       fresh=1, cache_read=2, cache_write=3, output=output, at_ms=1_000,
                       request_key="p-1:m1")


def test_repeat_keeps_the_first_session_and_counts_a_conflict(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    upgrade(path)
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        bind_source(connection, _source("ses-a"))
        first = UsageBatch((_event("ses-a", 4),), UsageCursor(offset=10))
        assert save_batch(connection, "prj", _source("ses-a"), first, complete=False) == 1
        bind_source(connection, _source("ses-b"))
        # The same request read again for another session: the fingerprint differs, the key not.
        again = UsageBatch((_event("ses-b", 4), _event("ses-b", 9)),
                           UsageCursor(offset=20, gap="The log was truncated"))
        assert save_batch(connection, "prj", _source("ses-b"), again, complete=False) == 0
        rows = connection.execute(
            """SELECT work_session_id, output_tokens, provider_request_key, requests_known,
            provider_session_id FROM token_usage_events""").fetchall()
        assert rows == [("ses-a", 4, "p-1:m1", 1, "p-1")]
        stored = find_source(connection, UsageLogKind.CLAUDE_TRANSCRIPT, "p-1")
        assert stored is not None
        assert (stored.state, stored.cursor.offset) == ("rotated", 20)
        assert connection.execute("SELECT conflicts FROM usage_sources").fetchone() == (1,)


def test_old_rows_keep_their_tokens_and_exact_requests_are_marked(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    upgrade(path, "0020")
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        for ident, agent in (("e1", "claude"), ("e2", "codex")):
            connection.execute(
                """INSERT INTO token_usage_events (event_id, event_fingerprint, project_id,
                tab_id, agent_kind, model_name, source, output_tokens, recorded_at_epoch_ms)
                VALUES (?, ?, 'prj', 't', ?, 'm', 'usage_log', 5, 1)""",
                (ident, "fp-" + ident, agent)).close()
        connection.execute(
            """INSERT INTO usage_sources (agent_kind, provider_session_id, work_session_id,
            state, updated_at_epoch_ms) VALUES ('codex', 'r', 's', 'read', 1)""").close()
    upgrade(path)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            """SELECT agent_kind, output_tokens, requests_known, provider_request_key
            FROM token_usage_events ORDER BY event_id""").fetchall() == [
            ("claude", 5, 1, None), ("codex", 5, None, None)]
        assert connection.execute(
            "SELECT state, conflicts FROM usage_sources").fetchall() == [("read", 0)]
