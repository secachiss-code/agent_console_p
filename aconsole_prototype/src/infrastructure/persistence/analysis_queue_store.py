"""Write the wanted reports, the runs and their validated results.

Every function runs inside one writer transaction. A report counts only
through its input key: a target becomes fresh when a result with exactly its
key exists, so a late report for older bytes is kept but never shown as current.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from time import time_ns

import msgspec

from domain.analysis.analysis_dto import Finding, Run, Target
from domain.analysis.analysis_enums import RunState, TargetState
from infrastructure.persistence.file_inventory_store import bump

_KEPT_RUNS = 500
_ORPHANS = """DELETE FROM analysis_results WHERE input_key NOT IN
    (SELECT input_key FROM analysis_targets) AND input_key NOT IN
    (SELECT input_key FROM session_baseline_scopes WHERE input_key IS NOT NULL)
    AND run_id NOT IN (SELECT run_id FROM analysis_runs
        ORDER BY started_at_epoch_ms DESC LIMIT ?)"""
_OLD_RUNS = """DELETE FROM analysis_runs WHERE kind != 'profile' AND run_id NOT IN
    (SELECT run_id FROM analysis_results) AND run_id NOT IN
    (SELECT run_id FROM analysis_targets WHERE run_id IS NOT NULL) AND run_id NOT IN
    (SELECT run_id FROM analysis_runs ORDER BY started_at_epoch_ms DESC LIMIT ?)"""

type TargetKey = tuple[str, str, str]


def load_targets(connection: sqlite3.Connection) -> dict[TargetKey, Target]:
    with closing(connection.execute(
        """SELECT extension_id, check_id, scope, input_key, tool_key, state, run_id
        FROM analysis_targets""",
    )) as cursor:
        rows: list[tuple[str, str, str, str, str, str, str | None]] = cursor.fetchall()
    return {(ext, check, scope): Target(ext, check, scope, key, tool, TargetState(state), run)
            for ext, check, scope, key, tool, state, run in rows}


def recover(connection: sqlite3.Connection) -> None:
    """Close runs that an earlier daemon did not finish and drop old history."""
    connection.execute(
        """UPDATE analysis_runs SET state = 'cancelled', finished_at_epoch_ms = ?,
        reason = 'AConsole stopped before the check finished' WHERE state = 'running'""",
        (_now(),)).close()
    connection.execute(_ORPHANS, (_KEPT_RUNS,)).close()
    connection.execute(_OLD_RUNS, (_KEPT_RUNS,)).close()


def plan_targets(
    connection: sqlite3.Connection, wanted: Mapping[TargetKey, Target],
) -> dict[TargetKey, Target]:
    """Replace the targets with ``wanted``; equal inputs take their saved result back."""
    current = load_targets(connection)
    gone = [key for key in current if key not in wanted]
    fresh = [item for key, item in wanted.items()
             if (old := current.get(key)) is None or old.input_key != item.input_key]
    if not gone and not fresh:
        return current
    connection.executemany(
        "DELETE FROM analysis_targets WHERE extension_id = ? AND check_id = ? AND scope = ?",
        gone).close()
    connection.executemany(
        """INSERT OR REPLACE INTO analysis_targets
        SELECT ?, ?, ?, ?, ?, CASE WHEN found.run_id IS NULL THEN 'pending' ELSE 'fresh' END,
        found.run_id FROM (SELECT (SELECT run_id FROM analysis_results WHERE input_key = ?)
        AS run_id) AS found""",
        [(item.extension_id, item.check_id, item.scope, item.input_key, item.tool_key,
          item.input_key) for item in fresh]).close()
    _ = bump(connection)
    return load_targets(connection)


def start_run(connection: sqlite3.Connection, run: Run) -> None:
    connection.execute(
        """INSERT INTO analysis_runs (run_id, extension_id, check_id, kind, package_sha256,
        revision, trigger_kind, state, files, started_at_epoch_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
        (run.run_id, run.extension_id, run.check_id, run.kind.value, run.package_sha256,
         run.revision, run.trigger.value, run.files, run.started_at_ms)).close()
    _ = bump(connection)


def finish_run(
    connection: sqlite3.Connection, run: Run, targets: Iterable[Target],
    findings: Mapping[str, Sequence[Finding]],
) -> None:
    """Save the outcome; ``findings`` holds the report by scope for a success."""
    measured = None if run.measurement is None else msgspec.json.encode(run.measurement).decode()
    connection.execute(
        """UPDATE analysis_runs SET state = ?, finished_at_epoch_ms = ?, reason = ?,
        measurement_json = ? WHERE run_id = ?""",
        (run.state.value, run.finished_at_ms, run.reason, measured, run.run_id)).close()
    succeeded = run.state is RunState.SUCCEEDED
    for target in targets:
        if succeeded:
            _save_result(connection, target, run.run_id, findings.get(target.scope, ()))
        if run.state is not RunState.CANCELLED:
            connection.execute(
                """UPDATE analysis_targets SET state = ?, run_id = ?
                WHERE extension_id = ? AND check_id = ? AND scope = ? AND input_key = ?""",
                (TargetState.FRESH if succeeded else TargetState.FAILED, run.run_id,
                 target.extension_id, target.check_id, target.scope, target.input_key)).close()
    _ = bump(connection)


def retry_failed(connection: sqlite3.Connection, extension_id: str, check_id: str) -> None:
    connection.execute(
        """UPDATE analysis_targets SET state = 'pending'
        WHERE extension_id = ? AND check_id = ? AND state = 'failed'""",
        (extension_id, check_id)).close()
    _ = bump(connection)


def _save_result(
    connection: sqlite3.Connection, target: Target, run_id: str, findings: Sequence[Finding],
) -> None:
    connection.execute("DELETE FROM analysis_results WHERE input_key = ?",
                       (target.input_key,)).close()
    connection.execute("INSERT INTO analysis_results VALUES (?, ?)",
                       (target.input_key, run_id)).close()
    connection.executemany(
        "INSERT INTO analysis_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(target.input_key, number, item.rule, item.severity.value, item.path, item.line,
          item.column, item.message, item.fingerprint)
         for number, item in enumerate(findings)]).close()


def _now() -> int:
    return time_ns() // 1_000_000
