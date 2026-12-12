"""Combine read-only answers of several project databases.

Each database is opened for one read with ``mode=ro``: the selected project
does not change and no migration runs. A database that cannot answer is
reported by name instead of silently lowering the result.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing

from application.use_cases.usage_totals import UsageTotals
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.code_index_reads import index_counts, line_hits
from infrastructure.persistence.project_connection import open_project_reader
from infrastructure.persistence.token_usage_reads import read_totals
from infrastructure.persistence.usage_report_reads import usage_rows
from infrastructure.persistence.visible_projects_dto import MissingProject, VisibleProject

_HITS = 100


def all_totals(
    projects: Iterable[VisibleProject],
) -> tuple[tuple[tuple[VisibleProject, UsageTotals], ...], tuple[MissingProject, ...]]:
    """Saved usage per project, sessions that are closed or deleted included."""
    return _collect(projects, lambda connection, project:
                    read_totals(connection, project.project_id))


def all_usage_rows(projects: Iterable[VisibleProject]) -> tuple[dict[str, object], ...]:
    """Daily usage of every readable project; a row's owner is its project."""
    found, _ = _collect(projects, lambda connection, project:
                        usage_rows(connection, project.project_id))
    return tuple({**row, "owner": project.project_id} for project, rows in found for row in rows)


def all_hits(
    projects: Iterable[VisibleProject], query: str,
) -> tuple[tuple[dict[str, object], ...], tuple[MissingProject, ...]]:
    """At most 100 matches, shared fairly between the projects that have any."""

    def search(
        connection: sqlite3.Connection, project: VisibleProject,
    ) -> tuple[dict[str, object], ...]:
        if index_counts(connection)[0] == 0:
            raise LookupError("not indexed yet")
        return line_hits(connection, project.project_id, query, limit=_HITS)

    found, missing = _collect(projects, search)
    hits: list[dict[str, object]] = []
    waiting = sorted(found, key=lambda item: len(item[1]))
    shares: dict[str, int] = {}
    left = _HITS
    for position, (project, matches) in enumerate(waiting):
        share = min(len(matches), left // (len(waiting) - position))
        shares[project.project_id] = share
        left -= share
    for project, matches in found:
        hits.extend({**match, "project_name": project.name, "project_root": project.root}
                    for match in matches[:shares[project.project_id]])
    return tuple(hits), missing


def _collect[T](
    projects: Iterable[VisibleProject], read: Callable[[sqlite3.Connection, VisibleProject], T],
) -> tuple[tuple[tuple[VisibleProject, T], ...], tuple[MissingProject, ...]]:
    found: list[tuple[VisibleProject, T]] = []
    missing: list[MissingProject] = []
    for project in projects:
        try:
            if project.state_path is None:
                raise LookupError("no saved database")
            with closing(open_project_reader(project.state_path)) as connection:
                found.append((project, read(connection, project)))
        except (LookupError, OSError, sqlite3.Error, AconsoleError) as error:
            reason = str(error) if isinstance(error, LookupError) else "database unavailable"
            missing.append(MissingProject(project.project_id, project.name, project.root, reason))
    return tuple(found), tuple(missing)
