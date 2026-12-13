"""Count the project state where it is stored."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Collection
from contextlib import closing
from dataclasses import dataclass

from application.interfaces.outbound.project_state_protocol import (
    CheckFacts,
    SessionFacts,
    StateFacts,
)
from domain.analysis.analysis_dto import EnabledCheck, FileRecord
from domain.analysis.analysis_enums import FileState, SessionMark, TargetState
from domain.analysis.check_keys import matches
from domain.quality.finding_enums import FindingSeverity
from infrastructure.persistence.file_inventory_store import counters
from infrastructure.persistence.session_marks import count_marks, find_baseline


@dataclass(frozen=True, slots=True)
class LiveState:
    """What the index and the queue know beyond the database."""

    checks: tuple[EnabledCheck, ...]
    running: frozenset[tuple[str, str]]
    observed_at_ms: int | None
    planned_revision: int
    """The revision the targets were made for, -1 while a newer plan is being made."""
    indexing: bool
    index_error: str | None


def read_facts(connection: sqlite3.Connection, live: LiveState) -> StateFacts:
    revision, state_seq = counters(connection)
    counts: defaultdict[tuple[str, str], dict[TargetState, int]] = defaultdict(dict)
    with closing(connection.execute(
        """SELECT state, extension_id, check_id, COUNT(*) FROM analysis_targets
        GROUP BY state, extension_id, check_id""")) as cursor:
        rows: list[tuple[str, str, str, int]] = cursor.fetchall()
    for state, extension, check, count in rows:
        counts[extension, check][TargetState(state)] = count
    with closing(connection.execute(
        "SELECT path FROM file_inventory WHERE state IN ('unreadable', 'too_large')")) as cursor:
        unread: list[tuple[str]] = cursor.fetchall()
    with closing(connection.execute(
        """SELECT EXISTS (SELECT 1 FROM analysis_findings AS f CROSS JOIN analysis_targets
        AS target ON target.input_key = f.input_key WHERE target.state = 'fresh')""")) as cursor:
        found: list[tuple[int]] = cursor.fetchall()
    return StateFacts(
        revision=revision, state_seq=state_seq, observed_at_ms=live.observed_at_ms,
        updating=live.indexing or live.planned_revision != revision,
        index_error=live.index_error, has_findings=found[0][0] == 1,
        checks=tuple(CheckFacts(
            check, check.key in live.running, counts[check.key],
            _reason(connection, check.key) if counts[check.key].get(TargetState.FAILED) else "",
            sum(matches(path, check.spec.files) for (path,) in unread))
            for check in live.checks))


def count_files(connection: sqlite3.Connection) -> dict[FileState, int]:
    with closing(connection.execute(
        "SELECT state, COUNT(*) FROM file_inventory GROUP BY state")) as cursor:
        rows: list[tuple[str, int]] = cursor.fetchall()
    return {FileState(state): count for state, count in rows}


def count_findings(connection: sqlite3.Connection) -> dict[FindingSeverity, int]:
    with closing(connection.execute(
        """SELECT severity, COUNT(*) FROM analysis_targets JOIN analysis_findings
        USING (input_key) WHERE state = 'fresh' GROUP BY severity""")) as cursor:
        rows: list[tuple[str, int]] = cursor.fetchall()
    return {FindingSeverity(severity): count for severity, count in rows}


def compare_session(connection: sqlite3.Connection, session_id: str | None) -> SessionFacts:
    base = find_baseline(connection, session_id)
    if base is None:
        return SessionFacts()
    counts = count_marks(connection, base)
    grown = {severity: counts.get((SessionMark.NEW, severity), 0)
             + counts.get((SessionMark.WORSE, severity), 0) for severity in FindingSeverity}
    return SessionFacts(base.revision, base.created_at_ms, grown, sum(
        count for (mark, _), count in counts.items() if mark is SessionMark.NO_BASE))


def find_record(connection: sqlite3.Connection, path: str) -> tuple[FileRecord, bool] | None:
    """The record of a file and whether its saved symbols belong to earlier bytes."""
    with closing(connection.execute(
        """SELECT digest, size, state, error, body_hash IS NOT NULL AND body_hash != digest
        FROM file_inventory LEFT JOIN code_files USING (path) WHERE path = ?""", (path,),
    )) as cursor:
        rows: list[tuple[str, int, str, str, int]] = cursor.fetchall()
    if not rows:
        return None
    digest, size, state, error, outdated = rows[0]
    return FileRecord(path, digest, size, FileState(state), error), outdated == 1


def file_checks(
    connection: sqlite3.Connection, checks: Collection[EnabledCheck], path: str,
) -> dict[str, TargetState]:
    """The state of each check for a file. A project check answers for all its files."""
    found: dict[str, TargetState] = {}
    for check in checks:
        with closing(connection.execute(
            """SELECT state FROM analysis_targets WHERE extension_id = ? AND check_id = ?
            AND scope IN ('', ?)""", (*check.key, path))) as cursor:
            rows: list[tuple[str]] = cursor.fetchall()
        found.update(("/".join(check.key), TargetState(state)) for (state,) in rows)
    return found


def _reason(connection: sqlite3.Connection, key: tuple[str, str]) -> str:
    with closing(connection.execute(
        """SELECT run.reason FROM analysis_targets AS target CROSS JOIN analysis_runs AS run
        ON run.run_id = target.run_id WHERE target.state = 'failed' AND target.extension_id = ?
        AND target.check_id = ? ORDER BY target.rowid LIMIT 1""", key)) as cursor:
        rows: list[tuple[str]] = cursor.fetchall()
    return rows[0][0] if rows else ""
