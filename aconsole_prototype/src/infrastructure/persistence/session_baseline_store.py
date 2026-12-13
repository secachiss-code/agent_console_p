"""Remember what a session saw at its first start."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from time import time_ns

from infrastructure.persistence.file_inventory_store import bump, counters


def capture_baseline(
    connection: sqlite3.Connection, session_id: str, tools: Mapping[tuple[str, str], str],
    *, replace: bool = False,
) -> bool:
    """Save the current reports once; ``replace`` is the person's explicit reset.

    ``tools`` holds the tool keys of the enabled checks. The scopes refer to
    results by key, and a scope without a fresh report is saved without one.
    """
    with closing(connection.execute(
        "SELECT 1 FROM session_baselines WHERE session_id = ?", (session_id,),
    )) as cursor:
        exists = bool(cursor.fetchall())
    if exists and not replace:
        return False
    connection.execute("DELETE FROM session_baselines WHERE session_id = ?",
                       (session_id,)).close()
    connection.execute("INSERT INTO session_baselines VALUES (?, ?, ?)",
                       (session_id, counters(connection)[0], time_ns() // 1_000_000)).close()
    connection.executemany(
        "INSERT INTO session_baseline_checks VALUES (?, ?, ?, ?)",
        [(session_id, *check, key) for check, key in tools.items()]).close()
    connection.execute(
        """INSERT INTO session_baseline_scopes
        SELECT ?, extension_id, check_id, scope,
        CASE WHEN state = 'fresh' THEN input_key END FROM analysis_targets""",
        (session_id,)).close()
    _ = bump(connection)
    return True
