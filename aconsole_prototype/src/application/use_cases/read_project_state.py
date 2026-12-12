"""Answer questions about the project. Reading never starts a check."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import final

from application.interfaces.outbound.project_state_protocol import (
    IProjectStateSource,
    ProjectState,
)
from application.use_cases.project_state_summary import APPEARED, freshness, summarize
from contracts import project_state_dto as dto
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.analysis.analysis_dto import LocatedFinding, Run
from domain.analysis.analysis_enums import SessionMark, TargetState
from domain.analysis.check_keys import digest
from domain.analysis.session_comparison import mark_findings
from domain.quality.finding_enums import FindingSeverity

MAX_ANSWER = 32 * 1024
_MAX_LIMIT = 100
_ENVELOPE = 4096  # room for freshness and counters next to the items


@final
class ReadProjectState:
    """``size`` measures an encoded value; ``session_id`` is fixed by the caller's access."""

    def __init__(self, source: IProjectStateSource, size: Callable[[object], int]) -> None:
        self._source = source
        self._size = size

    async def status(self, session_id: str | None) -> dto.ProjectStatus:
        return summarize(await self._source.state(session_id), session_id)

    async def findings(
        self, session_id: str | None, query: dto.FindingsQuery,
    ) -> dto.FindingsPage:
        if query.severity and query.severity not in FindingSeverity:
            raise _invalid("severity must be error, warning or info")
        state = await self._source.state(session_id)
        items = [_item(item, mark) for item, mark in mark_findings(state.findings, state.baseline)
                 if _matches(item, mark, query)]
        page, cursor = self._page(state, items, query.limit, query.cursor, repr((
            session_id, query.path, query.rule, query.severity, query.since_start)))
        return dto.FindingsPage(freshness=freshness(state), total=len(items), items=page,
                                next_cursor=cursor)

    async def runs(self, session_id: str | None, query: dto.RunsQuery) -> dto.RunsPage:
        state = await self._source.state(session_id)
        blamed = {target.run_id for target in state.targets if target.state is TargetState.FAILED}
        chosen = [run for run in state.runs
                  if query.run_id in ("", run.run_id)
                  and (not query.failed or run.run_id in blamed)]
        items = [self._run(run, state, MAX_ANSWER - 3 * _ENVELOPE if query.run_id else _ENVELOPE)
                 for run in chosen]
        page, cursor = self._page(state, items, query.limit, query.cursor,
                                  repr((query.run_id, query.failed)))
        return dto.RunsPage(freshness=freshness(state), total=len(items), items=page,
                            next_cursor=cursor)

    async def file_context(self, session_id: str | None, query: dto.FileQuery) -> dto.FileContext:
        path = query.path.removeprefix("./")
        state = await self._source.state(session_id)
        record = state.files.get(path)
        if record is None:
            raise _invalid(f"The inventory has no file {path[:200]}",
                           "Use a path relative to the project root")
        details = await self._source.file(path)
        marked = [_item(item, mark) for item, mark in mark_findings(
            state.findings, state.baseline) if item.finding.path == path]
        findings, left = self._fit(marked, MAX_ANSWER - _ENVELOPE)
        symbols, left = self._fit(details.symbols, left)
        links, _ = self._fit(details.links, left)
        return dto.FileContext(
            freshness=freshness(state), path=path, state=record.state.value, error=record.error,
            digest=record.digest, symbols_outdated=details.outdated, symbols=symbols, links=links,
            checks={f"{item.extension_id}/{item.check_id}": item.state.value
                    for item in state.targets if item.scope in ("", path)},
            findings=findings,
            truncated=(len(findings), len(symbols), len(links))
            != (len(marked), len(details.symbols), len(details.links)))

    def _page[T](
        self, state: ProjectState, items: Sequence[T], limit: int, cursor: str, question: str,
    ) -> tuple[tuple[T, ...], str | None]:
        """A cursor is valid for the same question, revision and list."""
        if not 1 <= limit <= _MAX_LIMIT:
            raise _invalid(f"limit must be between 1 and {_MAX_LIMIT}")
        mark = f"{state.revision}-{digest(question, repr(items))[:12]}"
        start = 0
        if cursor:
            known, _, offset = cursor.partition(":")
            if known != mark or not offset.isdecimal():
                raise _invalid("The list has changed since this cursor was issued",
                               "Start again without a cursor")
            start = int(offset)
        page, _ = self._fit(items[start:start + limit], MAX_ANSWER - _ENVELOPE)
        end = start + len(page)
        return page, f"{mark}:{end}" if end < len(items) else None

    def _fit[T](self, items: Sequence[T], room: int) -> tuple[tuple[T, ...], int]:
        taken: list[T] = []
        for item in items:
            size = self._size(item) + 1
            if size > room:
                break
            room -= size
            taken.append(item)
        return tuple(taken), room

    def _run(self, run: Run, state: ProjectState, room: int) -> dto.RunItem:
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
            current=run.revision == state.revision, files=run.files,
            started_at_ms=run.started_at_ms, finished_at_ms=run.finished_at_ms,
            reason=run.reason, measurement=view)


def _matches(item: LocatedFinding, mark: SessionMark, query: dto.FindingsQuery) -> bool:
    folder = query.path.removeprefix("./").rstrip("/")
    path = item.finding.path
    return ((not folder or path == folder or path.startswith(f"{folder}/"))
            and query.rule in ("", item.finding.rule)
            and query.severity in ("", item.finding.severity.value)
            and (not query.since_start or mark in APPEARED))


def _item(item: LocatedFinding, mark: SessionMark) -> dto.FindingItem:
    found = item.finding
    return dto.FindingItem(
        extension_id=item.extension_id, check_id=item.check_id, rule=found.rule,
        severity=found.severity.value, path=found.path, line=found.line, column=found.column,
        message=found.message, since_start=mark.value)


def _invalid(message: str, hint: str = "") -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message, hint=hint)
