"""Groups of the current findings: by rule, check, file or folder, with exact sums.

The groups are counted by the database from the same filtered rows as the
list, so no page of findings is needed to draw a chart or a map.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import NamedTuple

from application.interfaces.outbound.project_state_protocol import FindingGroupRow, FindingsFilter
from domain.analysis.check_keys import digest
from infrastructure.persistence.finding_reads import condition_of, own_condition, version_of
from infrastructure.persistence.session_marks import Baseline, appeared


class GroupsList(NamedTuple):
    version: str
    total: int
    files: int
    errors: int
    warnings: int
    notes: int
    groups: int
    rows: tuple[FindingGroupRow, ...]


_SEVERITIES = """SUM(severity = 'error'), SUM(severity = 'warning'), SUM(severity = 'info'),
    COUNT(DISTINCT path)"""
_ROWS = """SELECT f.rowid AS id, target.extension_id AS extension_id, target.check_id AS check_id,
    f.rule AS rule, f.severity AS severity, f.path AS path, f.message AS message
    FROM analysis_findings AS f CROSS JOIN analysis_targets AS target
    ON target.input_key = f.input_key WHERE target.state = 'fresh'"""
_CHILD = """SELECT *, CASE WHEN instr(rest, '/') THEN substr(rest, 1, instr(rest, '/') - 1)
    ELSE rest END AS child, instr(rest, '/') = 0 AS leaf FROM (SELECT *, {} AS rest FROM ({}))"""
_COUNT = "SELECT COUNT(*) FROM (SELECT 1 FROM ({source}) GROUP BY {grouped})"
_GROUP_ROWS = """SELECT {key}, {shown}, {severities}, MIN(message), COUNT(*) AS amount
    FROM ({source}) GROUP BY {grouped}
    ORDER BY SUM(severity = 'error') > 0 DESC, amount DESC, 1 LIMIT :limit OFFSET :offset"""
_SUMS = "SELECT COUNT(*), {severities} FROM ({source})"
_GROUPS = {
    # The key, the shown columns (extension, check, rule, path, leaf), the grouped ones.
    "rule": ("extension_id || '/' || check_id || '/' || rule",
             "extension_id, check_id, rule, '', 1", "extension_id, check_id, rule"),
    "check": ("extension_id || '/' || check_id", "extension_id, check_id, '', '', 1",
              "extension_id, check_id"),
    "file": ("path", "'', '', '', path, 1", "path"),
    "directory": ("child", "'', '', '', child, leaf", "child, leaf"),
}
GROUP_BY = tuple(_GROUPS)


def read_groups(
    connection: sqlite3.Connection, base: Baseline | None, chosen: FindingsFilter, by: str,
    parent: str, offset: int, limit: int,
) -> GroupsList:
    """Groups of the filtered findings, largest first; the sums never depend on the page.

    ``directory`` groups the findings below ``parent`` by its direct children:
    a folder counts everything below it, a file is a leaf.
    """
    condition, values = condition_of(chosen)
    _, version = version_of(connection, condition, values)
    started = "" if base is None else f"{base.revision}:{base.created_at_ms}"
    if chosen.appeared:
        found = [] if base is None else appeared(connection, base, own_condition(condition), values)
        condition += " AND f.rowid IN (SELECT value FROM json_each(:ids))"
        values = {**values, "ids": json.dumps([ident for ident, _ in found])}
        started += f":{len(found)}"
    source = f"{_ROWS} AND {condition}"
    parent = parent.strip("/")
    if by == "directory":
        rest = "path"
        if parent:
            source += " AND f.path >= :parent || '/' AND f.path < :parent || '0'"
            values = {**values, "parent": parent}
            rest = "substr(path, length(:parent) + 2)"
        source = _CHILD.format(rest, source)
    key, shown, grouped = _GROUPS[by]
    with closing(connection.execute(
            _SUMS.format(severities=_SEVERITIES, source=source), values)) as cursor:
        sums: list[tuple[int, int | None, int | None, int | None, int]] = cursor.fetchall()
    total, errors, warnings, notes, files = sums[0]
    with closing(connection.execute(
            _COUNT.format(source=source, grouped=grouped), values)) as cursor:
        counted: list[tuple[int]] = cursor.fetchall()
    with closing(connection.execute(
        _GROUP_ROWS.format(
            key=key, shown=shown, severities=_SEVERITIES, source=source, grouped=grouped),
        {**values, "limit": limit, "offset": offset})) as cursor:
        rows: list[tuple[str, str, str, str, str, int, int, int, int, int, str, int]] = (
            cursor.fetchall())
    return GroupsList(
        digest(started, version, by, parent), total, files, errors or 0, warnings or 0,
        notes or 0, counted[0][0],
        tuple(_group(row, f"{parent}/" if parent and by == "directory" else "") for row in rows))


def _group(row: tuple[str, str, str, str, str, int, int, int, int, int, str, int],
           parent: str) -> FindingGroupRow:
    path = parent + row[4] if row[4] else ""
    return FindingGroupRow(
        key=path or row[0], extension_id=row[1], check_id=row[2], rule=row[3], path=path,
        leaf=bool(row[5]), errors=row[6], warnings=row[7], notes=row[8], files=row[9],
        sample=row[10][:300])
