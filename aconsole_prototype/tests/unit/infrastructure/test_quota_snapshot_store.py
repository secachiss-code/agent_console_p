"""Quota observations are scoped to a registered profile and time bounded."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from time import time

from contracts.cli_limits_dto import CliQuotaWindow
from infrastructure.persistence.quota_snapshot_store import quota_report, save_windows


def test_quota_profile_windows_and_older_observations() -> None:
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript("""
            CREATE TABLE agent_profiles (agent_id TEXT PRIMARY KEY, updated_at_epoch_ms INTEGER);
            CREATE TABLE quota_snapshots (
                provider_id TEXT, window_kind TEXT, utilization_pct REAL,
                resets_at_epoch_ms INTEGER, source TEXT, updated_at_epoch_ms INTEGER,
                PRIMARY KEY (provider_id, window_kind));
            INSERT INTO agent_profiles VALUES ('profile-a', 0), ('profile-b', 0);
        """).close()
        now = int(time())
        save_windows(connection, "profile-a", "codex_rollout",
                     (CliQuotaWindow("5h", 96, now + 100),), now * 1000)
        save_windows(connection, "profile-a", "codex_rollout",
                     (CliQuotaWindow("5h", 1, now + 100),), now * 1000 - 1)
        save_windows(connection, "profile-b", "claude_statusline",
                     (CliQuotaWindow("5h", 2, now + 100), CliQuotaWindow("7d", 99, now - 1),
                      CliQuotaWindow("Spend", 90, None)), now * 1000)
        report = quota_report(connection)
        assert [(row["profile_id"], row["used_percent"], row["severity"]) for row in report] == [
            ("profile-a", 96, "critical"), ("profile-b", 2, "ok")]
        connection.execute("UPDATE agent_profiles SET updated_at_epoch_ms = ? WHERE agent_id = ?",
                           (now * 1000 + 1, "profile-a")).close()
        assert [row["profile_id"] for row in quota_report(connection)] == ["profile-b"]
