"""``usage.read`` and ``usage.events``: one report builder for the session, project and all.

The session and project scopes read the open project's database through its
pool; ``all`` opens every visible project's database once, read-only and
without migrating it. A database that cannot answer is named in
``coverage.missing_projects`` instead of lowering the total silently.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from application.use_cases.usage_report_builder import build_report, default_period
from application.use_cases.usage_report_dto import ProjectUsage, UsageQuery
from bootstrap.browser_errors import invalid
from bootstrap.workspace_services import WorkspaceServices
from contracts.usage_command_dto import (
    UsageEventsParams,
    UsageFilters,
    UsagePeriod,
    UsageReadParams,
)
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.usage_report_reads import read_project_usage, read_usage_events
from infrastructure.persistence.visible_projects_reads import all_usage, all_usage_events

_SCOPES = ("session", "project", "all")
_BUCKETS = ("day", "month", "year")
_MAX_DAYS = 366 * 20
_MAX_FILTER = 200
_MAX_EVENTS = 200


def usage_query(
    *, scope: str, session_id: str, tz: str, period: UsagePeriod | None, bucket: str,
    filters: UsageFilters,
) -> UsageQuery:
    if scope not in _SCOPES:
        raise invalid("Unknown token usage scope.")
    if bucket not in _BUCKETS:
        raise invalid("The step must be day, month or year.")
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise invalid("Unknown time zone.") from error
    if period is None:
        start, end = default_period(zone)
    else:
        try:
            start, end = date.fromisoformat(period.start), date.fromisoformat(period.end)
        except ValueError as error:
            raise invalid("The period needs dates as YYYY-MM-DD.") from error
    if not start < end or end - start > timedelta(days=_MAX_DAYS):
        raise invalid("The period must end after it starts and span at most 20 years.")
    lists = (filters.agent, filters.model, filters.session_ids, filters.project_ids)
    if any(len(values) > _MAX_FILTER or any(len(item) > 256 for item in values)
           for values in lists):
        raise invalid("A filter is too long.")
    return UsageQuery(
        tz=zone, start=start, end=end, bucket=bucket,
        session_id=session_id if scope == "session" else None,
        agents=filters.agent, models=filters.model, session_ids=filters.session_ids,
        project_ids=filters.project_ids)


async def read_usage(
    resources: ProjectResources, services: WorkspaceServices, raw: UsageReadParams,
) -> dict[str, object]:
    query = usage_query(scope=raw.scope, session_id=raw.session_id, tz=raw.tz,
                        period=raw.period, bucket=raw.bucket, filters=raw.filters)
    return await report(resources, services, raw.scope, query)


async def report(
    resources: ProjectResources, services: WorkspaceServices, scope: str, query: UsageQuery,
) -> dict[str, object]:
    if scope != "all":
        part = await asyncio.to_thread(_read_one, resources, query)
        return build_report((part,), query, scope=scope)
    projects = tuple(project for project in services.visible_projects()
                     if not query.project_ids or project.project_id in query.project_ids)
    found, missing = await asyncio.to_thread(all_usage, projects, query)
    return build_report(
        found, query, scope=scope, missing=((item.project_id, item.reason) for item in missing),
        names={project.project_id: project.name for project in projects})


async def read_events(
    resources: ProjectResources, services: WorkspaceServices, raw: UsageEventsParams,
) -> dict[str, object]:
    """One page of the saved events of a slice, newest first."""
    query = usage_query(scope=raw.scope, session_id=raw.session_id, tz=raw.tz,
                        period=raw.period, bucket="day", filters=raw.filters)
    limit = max(1, min(raw.limit, _MAX_EVENTS))
    before = _cursor(raw.cursor)
    missing: list[dict[str, str]] = []
    if raw.scope != "all":
        rows = await asyncio.to_thread(_events_one, resources, query, before, limit + 1)
    else:
        projects = tuple(project for project in services.visible_projects()
                         if not query.project_ids or project.project_id in query.project_ids)
        rows, lost = await asyncio.to_thread(
            lambda: all_usage_events(projects, query, before=before, limit=limit + 1))
        missing = [{"project_id": item.project_id, "reason": item.reason} for item in lost]
    page = rows[:limit]
    for row in page:
        row["attribution"] = ("unattributed" if not row.get("session_id")
                              else "deleted" if row.get("session_title") is None else "session")
        row["plan"] = "unbound" if not row.pop("plan_node_id", None) else "bound"
        _ = row.pop("attempt_no", None)
    following = f"{page[-1]['at_ms']}:{page[-1]['event_id']}" if len(rows) > limit else ""
    return {"events": page, "next_cursor": following, "missing_projects": missing,
            "tz": query.tz.key}


def _read_one(resources: ProjectResources, query: UsageQuery) -> ProjectUsage:
    with resources.reads.connection() as connection:
        return read_project_usage(connection, resources.project_id, query)


def _events_one(
    resources: ProjectResources, query: UsageQuery, before: tuple[int, str] | None, limit: int,
) -> list[dict[str, object]]:
    with resources.reads.connection() as connection:
        rows, names = read_usage_events(connection, resources.project_id, query,
                                        before=before, limit=limit)
    return [{**row, "project_id": resources.project_id,
             "session_title": names.get(str(row["session_id"]))} for row in rows]


def _cursor(raw: str) -> tuple[int, str] | None:
    if not raw:
        return None
    moment, _, ident = raw.partition(":")
    try:
        return int(moment), ident
    except ValueError as error:
        raise invalid("Unknown page cursor.") from error
