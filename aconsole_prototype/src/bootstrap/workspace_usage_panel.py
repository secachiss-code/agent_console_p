"""Token totals of the session, the project, or all visible projects."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import asdict
from datetime import date

from application.use_cases.usage_totals import UsageTotals
from bootstrap.browser_errors import invalid
from bootstrap.workspace_services import WorkspaceServices
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.token_usage_reads import (
    read_totals,
    source_states,
    unlinked_sessions,
)
from infrastructure.persistence.usage_report_reads import session_titles, usage_rows
from infrastructure.persistence.visible_projects_dto import MissingProject
from infrastructure.persistence.visible_projects_reads import all_totals, all_usage_rows

_CHOICES = ({"id": "session", "title": "Эта сессия"},
            {"id": "project", "title": "Весь проект"},
            {"id": "all", "title": "Все проекты"})


async def usage_panel(
    resources: ProjectResources, services: WorkspaceServices, session_id: str, scope: str,
) -> dict[str, object]:
    if scope == "all":
        answer = await _all(services)
    elif scope in ("session", "project"):
        session = session_id if scope == "session" else None
        answer = await asyncio.to_thread(_one, resources, session)
    else:
        raise invalid("Unknown token usage scope.")
    return {"choices": _CHOICES, "selected": scope, **answer}


def _one(resources: ProjectResources, session: str | None) -> dict[str, object]:
    project = resources.project_id
    with resources.reads.connection() as connection:
        totals = read_totals(connection, project, session)
        states = source_states(connection, session)
        rows = usage_rows(connection, project, session)
        names = session_titles(connection, project)
        orphans = () if session else unlinked_sessions(connection, project)
    notes = [f"{agent}: {detail or 'usage is unavailable'}"
             for agent, state, detail in states if state in ("unavailable", "unlinked")]
    if totals.event_count == 0 and any(state == "linked" for _, state, _ in states):
        notes.append("A linked CLI has not written any usage yet.")
    if orphans:
        notes.append(f"No CLI log is linked to: {', '.join(orphans)}.")
    # Zero is a fact only when a source was read; otherwise usage is unknown.
    known = totals.event_count > 0 or any(state == "read" for _, state, _ in states)
    empty = " ".join(notes) or "No CLI log is linked to this session, so its usage is unknown."
    return {"data": {**_counters(totals), "session_id": session} if known else None,
            "report": _report(rows, names, "session"),
            "notice": " ".join(notes), "empty": empty}


def _report(rows: tuple[dict[str, object], ...], names: dict[str, str],
            owner: str) -> dict[str, object]:
    """``owner`` says what ``rows[i]["owner"]`` names: a session or a project."""
    return {"rows": rows, "names": names, "owner": owner, "today": date.today().isoformat()}


async def _all(services: WorkspaceServices) -> dict[str, object]:
    """The sum of saved events; a project without any is named, not shown as zero."""
    projects = services.visible_projects()
    found, missing = await asyncio.to_thread(all_totals, projects)
    report = await asyncio.to_thread(all_usage_rows, projects)
    spent = [(project, totals) for project, totals in found if totals.event_count]
    silent = ", ".join(project.name for project, totals in found if not totals.event_count)
    notes = [f"Partial total. Not included: {describe_missing(missing)}."] if missing else []
    if silent:
        notes.append(f"No usage has been saved for: {silent}.")
    title = "All projects (partial)" if missing else "All projects"
    rows = ({**_counters(_sum(totals for _, totals in spent)), "label": title}, *(
        {**_counters(totals), "label": f"{project.name} · {project.root}"}
        for project, totals in spent))
    names = {project.project_id: project.name for project in projects}
    return {"data": rows if spent else None, "report": _report(report, names, "project"),
            "notice": " ".join(notes),
            "empty": " ".join(notes) or "There are no projects in the list."}


def _sum(parts: Iterable[UsageTotals]) -> UsageTotals:
    columns = zip(*((item.event_count, item.fresh_input_tokens, item.cache_read_tokens,
                     item.cache_write_tokens, item.output_tokens, item.mcp_calls, item.mcp_bytes)
                    for item in parts), strict=True)
    return UsageTotals("all", *(sum(column) for column in columns))


def describe_missing(missing: Iterable[MissingProject]) -> str:
    return ", ".join(f"{item.name} ({item.root}): {item.reason}" for item in missing)


def _counters(totals: UsageTotals) -> dict[str, object]:
    return {**asdict(totals), "cost_usd_est": totals.cost_usd_est or None,
            "cache_read_pct": totals.cache_read_pct, "confirmed": True}
