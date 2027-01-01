"""``workspace.readPanel`` for tokens: the answer of earlier clients over the report builder.

Totals, daily rows and notes come from one snapshot per database, the same one
``usage.read`` uses; nothing is summed by a second query.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from application.use_cases.usage_report_builder import build_report, day_rows
from application.use_cases.usage_report_dto import UsageQuery
from bootstrap.browser_errors import invalid
from bootstrap.workspace_services import WorkspaceServices
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.usage_report_reads import read_project_usage
from infrastructure.persistence.visible_projects_dto import MissingProject
from infrastructure.persistence.visible_projects_reads import all_usage

_CHOICES = ({"id": "session", "title": "Эта сессия"},
            {"id": "project", "title": "Весь проект"},
            {"id": "all", "title": "Все проекты"})
_EPOCH = date(1900, 1, 1)
"""Everything saved: the old answer had no period."""


async def usage_panel(
    resources: ProjectResources, services: WorkspaceServices, session_id: str, scope: str,
) -> dict[str, object]:
    if scope not in ("session", "project", "all"):
        raise invalid("Unknown token usage scope.")
    zone = local_zone()
    query = UsageQuery(tz=zone, start=_EPOCH, end=_today(zone) + timedelta(days=2),
                       bucket="year", session_id=session_id if scope == "session" else None)
    if scope == "all":
        answer = await _all(services, query)
    else:
        answer = await asyncio.to_thread(_one, resources, query, scope)
    return {"choices": _CHOICES, "selected": scope, **answer}


def local_zone() -> ZoneInfo:
    """The zone of the daemon, which earlier answers used for their days."""
    named = os.environ.get("TZ", "").removeprefix(":")
    candidates = [named] if named else []
    try:
        link = str(Path("/etc/localtime").resolve())
        candidates.append(link.split("zoneinfo/", 1)[1] if "zoneinfo/" in link else "")
    except OSError:
        pass
    try:
        # /etc/localtime of a container is often a plain file without the name.
        candidates.append(Path("/etc/timezone").read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError):
        pass
    for name in candidates:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return ZoneInfo("UTC")


def _one(resources: ProjectResources, query: UsageQuery, scope: str) -> dict[str, object]:
    with resources.reads.connection() as connection:
        part = read_project_usage(connection, resources.project_id, query)
    built = build_report((part,), query, scope=scope)
    summary, coverage = _dict(built["summary"]), _dict(built["coverage"])
    notes = [f"{source['agent']}: {source['detail'] or 'usage is unavailable'}"
             for source in _sources(coverage)
             if source["state"] in ("unavailable", "unlinked", "rotated")]
    waiting = any(source["state"] == "waiting" for source in _sources(coverage))
    if summary["events"] == 0 and waiting:
        notes.append("A linked CLI has not written any usage yet.")
    if part.orphans:
        notes.append(f"No CLI log is linked to: {', '.join(part.orphans)}.")
    # Zero is a fact only when a source was read; otherwise usage is unknown.
    known = summary["events"] != 0 or any(
        source["state"] in ("read", "reading", "rotated") for source in _sources(coverage))
    empty = " ".join(notes) or "No CLI log is linked to this session, so its usage is unknown."
    data = {**_counters(summary, resources.project_id), "session_id": query.session_id}
    return {"data": data if known else None,
            "report": _report(day_rows((part,), query, owner_is_project=False),
                              dict(part.names), "session", query.tz),
            "notice": " ".join(notes), "empty": empty}


async def _all(services: WorkspaceServices, query: UsageQuery) -> dict[str, object]:
    """The sum of saved events; a project without any is named, not shown as zero."""
    projects = services.visible_projects()
    found, missing = await asyncio.to_thread(all_usage, projects, query)
    by_id = {project.project_id: project for project in projects}
    totals = [(part, _dict(build_report((part,), query, scope="all")["summary"]))
              for part in found]
    spent = [(part, summary) for part, summary in totals if summary["events"] != 0]
    silent = ", ".join(by_id[part.project_id].name for part, summary in totals
                       if summary["events"] == 0)
    notes = [f"Partial total. Not included: {describe_missing(missing)}."] if missing else []
    if silent:
        notes.append(f"No usage has been saved for: {silent}.")
    title = "All projects (partial)" if missing else "All projects"
    whole = _dict(build_report(found, query, scope="all")["summary"])
    rows = ({**_counters(whole, "all"), "label": title}, *(
        {**_counters(summary, part.project_id),
         "label": f"{by_id[part.project_id].name} · {by_id[part.project_id].root}"}
        for part, summary in spent))
    names = {project.project_id: project.name for project in projects}
    return {"data": rows if spent else None,
            "report": _report(day_rows(found, query, owner_is_project=True), names, "project",
                              query.tz),
            "notice": " ".join(notes),
            "empty": " ".join(notes) or "There are no projects in the list."}


def _report(rows: tuple[dict[str, object], ...], names: dict[str, str],
            owner: str, zone: ZoneInfo) -> dict[str, object]:
    """``owner`` says what ``rows[i]["owner"]`` names: a session or a project."""
    return {"rows": rows, "names": names, "owner": owner, "today": _today(zone).isoformat()}


def _today(zone: ZoneInfo) -> date:
    """The day in the zone of the rows: the process may have another one."""
    return datetime.now(zone).date()


def describe_missing(missing: Iterable[MissingProject]) -> str:
    return ", ".join(f"{item.name} ({item.root}): {item.reason}" for item in missing)


def _counters(summary: dict[str, object], project_id: str) -> dict[str, object]:
    return {"project_id": project_id, "event_count": summary["events"],
            "fresh_input_tokens": summary["fresh"], "cache_read_tokens": summary["cache_read"],
            "cache_write_tokens": summary["cache_write"], "output_tokens": summary["output"],
            "mcp_calls": 0, "mcp_bytes": 0, "cost_usd_est": None,
            "cache_read_pct": summary["cache_read_pct"], "confirmed": True}


def _dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _sources(coverage: dict[str, object]) -> list[dict[str, object]]:
    found = coverage.get("sources")
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []  # pyright: ignore[reportUnknownVariableType]


__all__ = ["describe_missing", "local_zone", "usage_panel"]
