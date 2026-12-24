"""Groups of the filtered findings; a cursor holds the place and the version of the list."""

from __future__ import annotations

from application.interfaces.outbound.project_state_protocol import IProjectStateSource
from application.use_cases.project_state_paging import (
    check_limit,
    cursor_position,
    findings_filter,
    invalid,
    list_mark,
    stale_cursor,
)
from application.use_cases.project_state_summary import freshness
from contracts.finding_group_dto import FindingGroup, GroupsPage, GroupsQuery
from contracts.project_state_dto import SeverityCounts
from domain.quality.finding_enums import FindingSeverity

GROUP_KINDS = ("rule", "file", "check", "directory")


async def read_groups(
    source: IProjectStateSource, session_id: str | None, query: GroupsQuery,
) -> GroupsPage:
    if query.severity and query.severity not in FindingSeverity:
        raise invalid("severity must be error, warning or info")
    if query.group_by not in GROUP_KINDS:
        raise invalid("group_by must be rule, file, check or directory")
    check_limit(query.limit)
    known, offset = cursor_position(query.cursor)
    parent = query.parent.removeprefix("./").strip("/")
    found = await source.groups(session_id, findings_filter(query), query.group_by, parent,
                                offset=offset or 0, limit=query.limit)
    mark = list_mark(found.facts.revision, found.version,
                     repr((session_id, question_of(query))))
    if query.cursor and known != mark:
        raise stale_cursor()
    end = (offset or 0) + len(found.rows)
    return GroupsPage(
        freshness=freshness(found.facts), group_by=query.group_by, parent=parent,
        total=found.total, files=found.files, groups=found.groups,
        totals=SeverityCounts(errors=found.errors, warnings=found.warnings, notes=found.notes),
        items=tuple(FindingGroup(
            kind=query.group_by, key=row.key, extension_id=row.extension_id,
            check_id=row.check_id, rule=row.rule, path=row.path, leaf=row.leaf,
            count=row.errors + row.warnings + row.notes, errors=row.errors,
            warnings=row.warnings, notes=row.notes, files=row.files, sample=row.sample)
            for row in found.rows),
        next_cursor=f"{mark}:{end}" if end < found.groups else None)


def question_of(query: GroupsQuery) -> tuple[object, ...]:
    """The question without its cursor and page size."""
    return (query.group_by, query.parent, query.path, query.rule, query.severity,
            query.extension, query.check_id, query.search, query.since_start, query.role)
