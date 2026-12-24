"""Cursors, limits and filters shared by the questions about the project state."""

from __future__ import annotations

from application.interfaces.outbound.project_state_protocol import FindingsFilter
from contracts.finding_group_dto import GroupsQuery
from contracts.project_query_dto import FindingsQuery
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.analysis.check_keys import digest

MAX_LIMIT = 100


def findings_filter(query: FindingsQuery | GroupsQuery) -> FindingsFilter:
    return FindingsFilter(
        query.path.removeprefix("./").rstrip("/"), query.rule, query.severity, query.since_start,
        query.extension, query.check_id, query.search.strip()[:200], query.role)


def list_mark(revision: int, version: str, question: str) -> str:
    """A cursor is valid for the same question, revision and list."""
    return f"{revision}-{digest(question, version)[:12]}"


def cursor_position(cursor: str) -> tuple[str, int | None]:
    if not cursor:
        return "", None
    mark, _, position = cursor.partition(":")
    if not position.isdecimal() or len(position) > 18:
        raise stale_cursor()
    return mark, int(position)


def check_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_LIMIT:
        raise invalid(f"limit must be between 1 and {MAX_LIMIT}")


def stale_cursor() -> AconsoleError:
    return invalid("The list has changed since this cursor was issued",
                   "Start again without a cursor")


def invalid(message: str, hint: str = "") -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message, hint=hint)
