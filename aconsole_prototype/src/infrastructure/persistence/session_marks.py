"""Tell which current findings appeared or grew since a session started.

Equal fingerprints are matched as a multiset: the most severe current finding
takes the most severe saved one, and those left over are new. A fingerprint
covers the rule, the path and the text of the line, so a report that is the same
as at the start needs no comparison, and neither does any other file.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection
from contextlib import closing
from dataclasses import dataclass

from domain.analysis.analysis_enums import SessionMark
from domain.quality.finding_enums import FindingSeverity

# ``comparable`` is false for another package or settings and for a scope that had no
# fresh report then. A file that was not there yet is comparable: all its findings are new.
_MARKED = """WITH moved AS MATERIALIZED (
    SELECT target.input_key, target.extension_id, target.check_id, scope.input_key AS base_key,
    tool.tool_key IS target.tool_key AND CASE WHEN scope.scope IS NULL
        THEN target.scope != '' ELSE scope.input_key IS NOT NULL END AS comparable
    FROM analysis_targets AS target
    LEFT JOIN session_baseline_checks AS tool ON tool.session_id = :session
        AND tool.extension_id = target.extension_id AND tool.check_id = target.check_id
    LEFT JOIN session_baseline_scopes AS scope ON scope.session_id = :session
        AND scope.extension_id = target.extension_id AND scope.check_id = target.check_id
        AND scope.scope = target.scope
    WHERE target.state = 'fresh' AND (:paths IS NULL OR target.scope = ''
        OR target.scope IN (SELECT value FROM json_each(:paths)))
    AND NOT (tool.tool_key IS target.tool_key AND scope.input_key IS target.input_key)
), present AS (
    SELECT f.rowid AS id, extension_id, check_id, comparable, fingerprint,
    CASE f.severity WHEN 'error' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END AS rank,
    f.severity, f.path, f.line, f.col, f.rule, f.ordinal, ROW_NUMBER() OVER (
        PARTITION BY extension_id, check_id, fingerprint
        ORDER BY CASE f.severity WHEN 'error' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END DESC,
        f.line, f.col, f.ordinal) AS place
    FROM moved CROSS JOIN analysis_findings AS f ON f.input_key = moved.input_key
    WHERE :paths IS NULL OR f.path IN (SELECT value FROM json_each(:paths))
), past AS MATERIALIZED (
    SELECT extension_id, check_id, fingerprint,
    CASE f.severity WHEN 'error' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END AS rank,
    ROW_NUMBER() OVER (
        PARTITION BY extension_id, check_id, fingerprint
        ORDER BY CASE f.severity WHEN 'error' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END DESC) AS place
    FROM moved CROSS JOIN analysis_findings AS f ON f.input_key = moved.base_key
    WHERE comparable AND (:paths IS NULL OR f.path IN (SELECT value FROM json_each(:paths)))
), marked AS (
    SELECT present.*, CASE WHEN NOT comparable THEN 'no_base' WHEN past.rank IS NULL THEN 'new'
        WHEN present.rank > past.rank THEN 'worse' ELSE 'known' END AS mark
    FROM present LEFT JOIN past USING (extension_id, check_id, fingerprint, place))
"""


@dataclass(frozen=True, slots=True)
class Baseline:
    """The moment a session is compared with."""

    session_id: str
    revision: int
    created_at_ms: int


def find_baseline(connection: sqlite3.Connection, session_id: str | None) -> Baseline | None:
    if session_id is None:
        return None
    with closing(connection.execute(
        "SELECT revision, created_at_epoch_ms FROM session_baselines WHERE session_id = ?",
        (session_id,),
    )) as cursor:
        rows: list[tuple[int, int]] = cursor.fetchall()
    return Baseline(session_id, *rows[0]) if rows else None


def count_marks(
    connection: sqlite3.Connection, base: Baseline,
) -> dict[tuple[SessionMark, FindingSeverity], int]:
    """Count the findings of every report that differs from the base."""
    with closing(connection.execute(
        f"{_MARKED} SELECT mark, severity, COUNT(*) FROM marked GROUP BY mark, severity",
        {"session": base.session_id, "paths": None},
    )) as cursor:
        rows: list[tuple[str, str, int]] = cursor.fetchall()
    return {(SessionMark(mark), FindingSeverity(severity)): count
            for mark, severity, count in rows}


def marks_in(
    connection: sqlite3.Connection, base: Baseline | None, paths: Collection[str],
) -> dict[int, SessionMark]:
    """Marks by finding. One that is absent has a report equal to the one in the base."""
    if base is None or not paths:
        return {}
    with closing(connection.execute(
        f"{_MARKED} SELECT id, mark FROM marked",
        {"session": base.session_id, "paths": json.dumps(sorted(paths))},
    )) as cursor:
        rows: list[tuple[int, str]] = cursor.fetchall()
    return {ident: SessionMark(mark) for ident, mark in rows}


def appeared(
    connection: sqlite3.Connection, base: Baseline, condition: str, values: dict[str, object],
) -> list[tuple[int, SessionMark]]:
    """New and worse findings in the order of the list; ``condition`` filters them after."""
    with closing(connection.execute(
        f"""{_MARKED} SELECT f.id, f.mark FROM marked AS f WHERE f.mark IN ('new', 'worse')
        AND {condition} ORDER BY path, line, col, rule, extension_id, check_id, ordinal""",
        {"session": base.session_id, "paths": None, **values},
    )) as cursor:
        rows: list[tuple[int, str]] = cursor.fetchall()
    return [(ident, SessionMark(mark)) for ident, mark in rows]
