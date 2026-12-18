"""Answer questions about the project. Reading never starts a check.

``detail``: ``full`` fits 32 KiB, ``compact`` 8 KiB with short messages. A page always
moves its cursor: a first finding larger than the answer comes alone, shortened, marked."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import final

import msgspec

from application.interfaces.outbound.project_state_protocol import (
    FindingsFilter,
    IProjectStateSource,
    MarkedFinding,
)
from application.use_cases.project_state_summary import freshness, summarize
from contracts import project_state_dto as dto
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.analysis.analysis_dto import Run
from domain.analysis.check_keys import digest
from domain.quality.finding_enums import FindingSeverity

MAX_ANSWER = 32 * 1024
COMPACT_ANSWER = 8 * 1024
_MAX_LIMIT = 100
_ENVELOPE = 4096  # room for freshness and counters next to the items
_COMPACT_ENVELOPE, _COMPACT_MESSAGE = 1536, 160
_DETAILS = ("", "compact", "full")


@final
class ReadProjectState:
    """``size`` measures an encoded value; ``session_id`` is fixed by the caller's access."""

    def __init__(self, source: IProjectStateSource, size: Callable[[object], int]) -> None:
        self._source = source
        self._size = size

    async def status(self, session_id: str | None) -> dto.ProjectStatus:
        return summarize(await self._source.summary(session_id), session_id)

    async def findings(
        self, session_id: str | None, query: dto.FindingsQuery, *, default: str = "full",
    ) -> dto.FindingsPage:
        """``default``: the detail of a query that names none."""
        if query.severity and query.severity not in FindingSeverity:
            raise _invalid("severity must be error, warning or info")
        _check_limit(query.limit)
        detail, room = _detail(query.detail, default)
        known, after = _position(query.cursor)
        part = await self._source.findings(session_id, FindingsFilter(
            query.path.removeprefix("./").rstrip("/"), query.rule, query.severity,
            query.since_start, query.extension), after=after, limit=query.limit + 1)
        mark = _mark(part.facts.revision, part.version, repr((session_id, query.path, query.rule,
                     query.severity, query.since_start, query.extension)))
        if query.cursor and known != mark:
            raise _stale()
        items = tuple(_item(found, detail) for found in part.items[:query.limit])
        page, _ = self._fit(items, room)
        if not page and items:
            page = (self._shorten(items[0], room),)
        more = len(page) < len(part.items)
        if more:
            after = part.items[len(page) - 1].position
        return dto.FindingsPage(
            freshness=freshness(part.facts), total=part.total, items=page,
            next_cursor=f"{mark}:{after or 0}" if more else None, detail=detail,
            truncated=any(item.truncated for item in page))

    async def runs(self, session_id: str | None, query: dto.RunsQuery) -> dto.RunsPage:
        del session_id  # The history is the same for every session.
        _check_limit(query.limit)
        history = await self._source.runs()
        revision = history.facts.revision
        chosen = [run for run in history.runs
                  if query.run_id in ("", run.run_id)
                  and (not query.failed or run.run_id in history.blamed)]
        items = [self._run(run, revision,
                           MAX_ANSWER - 3 * _ENVELOPE if query.run_id else _ENVELOPE)
                 for run in chosen]
        mark = _mark(revision, repr(items), repr((query.run_id, query.failed)))
        known, after = _position(query.cursor)
        if query.cursor and known != mark:
            raise _stale()
        start = after or 0
        page, _ = self._fit(items[start:start + query.limit], MAX_ANSWER - _ENVELOPE)
        end = start + len(page)
        return dto.RunsPage(freshness=freshness(history.facts), total=len(items), items=page,
                            next_cursor=f"{mark}:{end}" if end < len(items) else None)

    async def file_context(
        self, session_id: str | None, query: dto.FileQuery, *, default: str = "full",
    ) -> dto.FileContext:
        path = query.path.removeprefix("./")
        detail, room = _detail(query.detail, default)
        details = await self._source.file(session_id, path)
        record = details.record
        if record is None:
            raise _invalid(f"The inventory has no file {path[:200]}",
                           "Use a path relative to the project root")
        findings, left = self._fit(
            tuple(_item(found, detail) for found in details.findings), room)
        symbols, left = self._fit(details.symbols, left)
        links, _ = self._fit(details.links, left)
        return dto.FileContext(
            freshness=freshness(details.facts), path=path, state=record.state.value,
            error=record.error, digest=record.digest, symbols_outdated=details.outdated,
            symbols=symbols, links=links,
            checks={name: state.value for name, state in details.checks.items()},
            findings=findings, detail=detail,
            truncated=any(item.truncated for item in findings)
            or (len(findings), len(symbols), len(links))
            != (len(details.findings), len(details.symbols), len(details.links)))

    def _shorten(self, item: dto.FindingItem, room: int) -> dto.FindingItem:
        """The finding with as much of its message as ``room`` holds."""
        bare = msgspec.structs.replace(item, message="", truncated=True)
        left = max(0, room - self._size(bare) - 8)
        text = item.message.encode()[:left].decode(errors="ignore")
        return msgspec.structs.replace(bare, message=text)

    def _fit[T](self, items: Sequence[T], room: int) -> tuple[tuple[T, ...], int]:
        taken: list[T] = []
        for item in items:
            size = self._size(item) + 1
            if size > room:
                break
            room -= size
            taken.append(item)
        return tuple(taken), room

    def _run(self, run: Run, revision: int, room: int) -> dto.RunItem:
        measured = run.measurement
        view = None
        if measured is not None:
            functions, _ = self._fit(tuple(dto.FunctionItem(
                name=item.name, path=item.path, line=item.line, calls=item.calls,
                total_ms=item.total_ms, own_ms=item.own_ms) for item in measured.functions), room)
            view = dto.MeasurementItem(
                scenario=measured.scenario, duration_ms=measured.duration_ms,
                function_count=len(measured.functions), functions=functions)
        return dto.RunItem(
            run_id=run.run_id, extension_id=run.extension_id, check_id=run.check_id,
            kind=run.kind.value, state=run.state.value, revision=run.revision,
            current=run.revision == revision, files=run.files,
            started_at_ms=run.started_at_ms, finished_at_ms=run.finished_at_ms,
            reason=run.reason, measurement=view)


def _item(found: MarkedFinding, detail: str = "full") -> dto.FindingItem:
    item, finding = found.item, found.item.finding
    message = finding.message
    short = detail == "compact" and len(message) > _COMPACT_MESSAGE
    return dto.FindingItem(
        extension_id=item.extension_id, check_id=item.check_id, rule=finding.rule,
        severity=finding.severity.value, path=finding.path, line=finding.line,
        column=finding.column, message=message[:_COMPACT_MESSAGE - 1] + "…" if short else message,
        since_start=found.mark.value, truncated=short)


def _detail(asked: str, default: str) -> tuple[str, int]:
    """The chosen detail and the room for the items of its answer."""
    if asked not in _DETAILS:
        raise _invalid("detail must be compact or full")
    detail = asked or default
    if detail == "compact":
        return detail, COMPACT_ANSWER - _COMPACT_ENVELOPE
    return "full", MAX_ANSWER - _ENVELOPE


def _mark(revision: int, version: str, question: str) -> str:
    """A cursor is valid for the same question, revision and list."""
    return f"{revision}-{digest(question, version)[:12]}"


def _position(cursor: str) -> tuple[str, int | None]:
    if not cursor:
        return "", None
    mark, _, position = cursor.partition(":")
    if not position.isdecimal() or len(position) > 18:
        raise _stale()
    return mark, int(position)


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= _MAX_LIMIT:
        raise _invalid(f"limit must be between 1 and {_MAX_LIMIT}")


def _stale() -> AconsoleError:
    return _invalid("The list has changed since this cursor was issued",
                    "Start again without a cursor")


def _invalid(message: str, hint: str = "") -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message, hint=hint)
