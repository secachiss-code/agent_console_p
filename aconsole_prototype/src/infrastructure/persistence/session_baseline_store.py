"""Remember what a session saw at its first start."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Mapping
from contextlib import closing
from time import time_ns

from domain.analysis.analysis_dto import Baseline
from domain.quality.finding_enums import FindingSeverity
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


def load_baseline(connection: sqlite3.Connection, session_id: str) -> Baseline | None:
    with closing(connection.execute(
        "SELECT revision, created_at_epoch_ms FROM session_baselines WHERE session_id = ?",
        (session_id,),
    )) as cursor:
        heads: list[tuple[int, int]] = cursor.fetchall()
    if not heads:
        return None
    with closing(connection.execute(
        """SELECT extension_id, check_id, tool_key FROM session_baseline_checks
        WHERE session_id = ?""", (session_id,),
    )) as cursor:
        tools: list[tuple[str, str, str]] = cursor.fetchall()
    with closing(connection.execute(
        """SELECT extension_id, check_id, scope, input_key IS NOT NULL
        FROM session_baseline_scopes WHERE session_id = ?""", (session_id,),
    )) as cursor:
        scopes: list[tuple[str, str, str, int]] = cursor.fetchall()
    with closing(connection.execute(
        """SELECT extension_id, check_id, fingerprint, severity
        FROM session_baseline_scopes JOIN analysis_findings USING (input_key)
        WHERE session_id = ?""", (session_id,),
    )) as cursor:
        rows: list[tuple[str, str, str, str]] = cursor.fetchall()
    findings: defaultdict[tuple[str, str, str], list[FindingSeverity]] = defaultdict(list)
    for extension, check, fingerprint, severity in rows:
        findings[extension, check, fingerprint].append(FindingSeverity(severity))
    revision, created = heads[0]
    return Baseline(
        revision, created, {(extension, check): key for extension, check, key in tools},
        {(extension, check, scope): known == 1 for extension, check, scope, known in scopes},
        {key: tuple(values) for key, values in findings.items()})
