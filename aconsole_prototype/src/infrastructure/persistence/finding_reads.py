"""Select one part of the current findings without loading the rest.

A finding is current when its report was made from the newest bytes of its
scope. The list is ordered by place, and a part starts after the finding that
ended the previous one.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection
from contextlib import closing
from typing import NamedTuple

from application.interfaces.outbound.project_state_protocol import FindingsFilter, MarkedFinding
from domain.analysis.analysis_dto import Finding, LocatedFinding
from domain.analysis.analysis_enums import SessionMark
from domain.analysis.check_keys import digest
from domain.quality.finding_enums import FindingSeverity
from infrastructure.persistence.session_marks import Baseline, appeared, marks_in

_FINDINGS = """SELECT f.rowid, target.extension_id, target.check_id, target.scope,
    target.tool_key, f.rule, f.severity, f.path, f.line, f.col, f.message, f.fingerprint
    FROM analysis_findings AS f CROSS JOIN analysis_targets AS target
    ON target.input_key = f.input_key WHERE target.state = 'fresh'"""
_ORDER = """ORDER BY f.path, f.line, f.col, f.rule, target.extension_id, target.check_id,
    f.ordinal LIMIT :limit"""
_MARKED = """SELECT f.rowid, target.extension_id, target.check_id, target.scope,
    target.tool_key, f.rule, f.severity, f.path, f.line, f.col, f.message, f.fingerprint
    FROM analysis_findings AS f CROSS JOIN analysis_targets AS target
    ON target.input_key = f.input_key WHERE target.state = 'fresh'
    AND f.rowid IN (SELECT value FROM json_each(:ids))
    ORDER BY f.path, f.line, f.col, f.rule, target.extension_id, target.check_id,
    f.ordinal LIMIT :limit"""
_AFTER = """(f.path, f.line, f.col, f.rule) >= (:path1, :line1, :col1, :rule1)
    AND (f.path, f.line, f.col, f.rule, target.extension_id, target.check_id, f.ordinal)
    > (:path1, :line1, :col1, :rule1, :extension1, :check1, :ordinal1)"""
_VERSION = """SELECT COALESCE(SUM(amount), 0), group_concat(report, '') FROM (
    SELECT target.input_key || target.run_id AS report, COUNT(*) AS amount
    FROM analysis_targets AS target JOIN analysis_findings AS f
    ON f.input_key = target.input_key WHERE target.state = 'fresh' AND {}
    GROUP BY target.extension_id, target.check_id, target.scope)"""


class FindingsList(NamedTuple):
    version: str
    total: int
    items: tuple[MarkedFinding, ...]


def read_findings(
    connection: sqlite3.Connection, base: Baseline | None, chosen: FindingsFilter,
    after: int | None, limit: int,
) -> FindingsList:
    condition, values = condition_of(chosen)
    total, version = version_of(connection, condition, values)
    started = "" if base is None else f"{base.revision}:{base.created_at_ms}"
    version = digest(started, version)
    if not chosen.appeared:
        items = _part(connection, condition, values, after, limit)
        return FindingsList(version, total, _marked(connection, base, items))
    found = [] if base is None else appeared(connection, base, own_condition(condition), values)
    start = 0 if after is None else next(
        (index for index, (ident, _) in enumerate(found, 1) if ident == after), len(found))
    marks = dict(found[start:start + limit])
    items = _rows(connection, _MARKED,
        {"ids": json.dumps(list(marks)), "limit": limit})
    return FindingsList(version, len(found), tuple(
        MarkedFinding(ident, item, marks[ident]) for ident, item in items))


def file_findings(
    connection: sqlite3.Connection, base: Baseline | None, path: str, limit: int,
) -> tuple[MarkedFinding, ...]:
    return _marked(connection, base, _part(
        connection, "f.path = :path", {"path": path}, None, limit))


def condition_of(chosen: FindingsFilter) -> tuple[str, dict[str, object]]:
    """Name only the filters in use, so that the indexes can serve them."""
    parts, values = ["1"], dict[str, object]()
    if chosen.path:
        # "0" follows "/": the range holds everything below the folder.
        parts.append("(f.path = :path OR f.path >= :path || '/' AND f.path < :path || '0')")
        values["path"] = chosen.path
    for name, value in (("rule", chosen.rule), ("severity", chosen.severity)):
        if value:
            parts.append(f"f.{name} = :{name}")
            values[name] = value
    if chosen.extension:
        parts.append("target.extension_id = :extension")
        values["extension"] = chosen.extension
    if chosen.check_id:
        parts.append("target.check_id = :check_id")
        values["check_id"] = chosen.check_id
    if chosen.search.strip():
        # instr() takes the text as it is: nothing in it means a pattern.
        parts.append("""(instr(lower(f.path), :search) OR instr(lower(f.rule), :search)
            OR instr(lower(f.message), :search))""")
        values["search"] = chosen.search.strip().lower()
    if chosen.role in ROLE_GROUPS:
        parts.append("f.path IN (SELECT path FROM code_file_facts WHERE role = :role)")
        values["role"] = chosen.role
    return " AND ".join(parts), values


ROLE_GROUPS = ("source", "test", "ci")
"""The roles Diagnostics filters by; any other value means every file."""


def own_condition(condition: str) -> str:
    """The marked list carries the check of a finding in its own row."""
    return condition.replace("target.extension_id", "f.extension_id").replace(
        "target.check_id", "f.check_id")


def version_of(
    connection: sqlite3.Connection, condition: str, values: dict[str, object],
) -> tuple[int, str]:
    """Count the list and name the reports it is made of: a report never changes."""
    with closing(connection.execute(_VERSION.format(condition), values)) as cursor:
        rows: list[tuple[int, str | None]] = cursor.fetchall()
    return rows[0][0], rows[0][1] or ""


def _part(
    connection: sqlite3.Connection, condition: str, values: dict[str, object],
    after: int | None, limit: int,
) -> list[tuple[int, LocatedFinding]]:
    start = ""
    if after is not None:
        with closing(connection.execute(
            """SELECT path, line, col, rule, extension_id, check_id, ordinal
            FROM analysis_findings AS f JOIN analysis_targets USING (input_key)
            WHERE f.rowid = ?""", (after,),
        )) as cursor:
            places: list[tuple[str, int, int, str, str, str, int]] = cursor.fetchall()
        if not places:
            return []  # The list has changed, and its version says so.
        start = f" AND {_AFTER}"
        names = ("path1", "line1", "col1", "rule1", "extension1", "check1", "ordinal1")
        values = {**values, **dict(zip(names, places[0], strict=True))}
    return _rows(connection, f"{_FINDINGS} AND {condition}{start} {_ORDER}",
                 {**values, "limit": limit})


def _rows(
    connection: sqlite3.Connection, query: str, values: dict[str, object],
) -> list[tuple[int, LocatedFinding]]:
    with closing(connection.execute(query, values)) as cursor:
        rows: list[tuple[int, str, str, str, str, str, str, str, int, int, str, str]] = (
            cursor.fetchall())
    return [(ident, LocatedFinding(extension, check, scope, tool, Finding(
        rule, FindingSeverity(severity), path, line, column, message, fingerprint)))
        for ident, extension, check, scope, tool, rule, severity, path, line, column, message,
        fingerprint in rows]


def _marked(
    connection: sqlite3.Connection, base: Baseline | None,
    items: Collection[tuple[int, LocatedFinding]],
) -> tuple[MarkedFinding, ...]:
    marks = marks_in(connection, base, {item.finding.path for _, item in items})
    other = SessionMark.NO_BASE if base is None else SessionMark.KNOWN
    return tuple(MarkedFinding(ident, item, marks.get(ident, other)) for ident, item in items)

