"""Browser commands of «Исправить»: queue fixes of findings, follow and decide them."""

from __future__ import annotations

from typing import final

import msgspec

from application.interfaces.outbound.project_state_protocol import FindingsFilter
from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_sessions import require_session
from bootstrap.finding_fixes import FindingFixes
from bootstrap.project_analysis import ProjectAnalysis
from contracts import finding_fix_dto as dto
from presentation.transport.rpc_router import RpcRouter

_METHODS = ("auto", "model", "smart")
_MAX_QUEUE = 2000
_PAGE = 500


@final
class FixRpc:
    def __init__(self, projects: BrowserProjects) -> None:
        self._projects = projects

    def register(self, router: RpcRouter) -> None:
        router.register("fix.start", dto.FixStartParams, self.start)
        router.register("fix.queue", dto.FixQueueParams, self.queue)
        router.register("fix.detail", dto.FixRefParams, self.detail)
        router.register("fix.apply", dto.FixRefParams, self.apply)
        router.register("fix.discard", dto.FixRefParams, self.discard)

    async def start(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixStartParams) or raw.method not in _METHODS:
            raise _invalid("Choose how to fix: auto, model or smart.")
        if raw.method == "model" and not raw.profile_id:
            raise _invalid("Choose the CLI that makes the fix.")
        if not 1 <= raw.limit <= _MAX_QUEUE:
            raise _invalid(f"At most {_MAX_QUEUE} findings can be queued at once.")
        analysis, fixes = await self._open(principal, raw.session_id)
        targets = raw.findings
        if raw.choice is not None:
            targets = await _chosen(analysis, raw.session_id, raw.choice, raw.limit)
        if not targets:
            raise _invalid("No findings to fix.")
        added = fixes.add(targets, raw.method, raw.profile_id, raw.model)
        return msgspec.structs.replace(fixes.view(200), added=added)

    async def queue(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixQueueParams) or raw.action not in (
                "", "pause", "resume", "stop", "retry") or not 1 <= raw.limit <= 1000:
            raise _invalid("Invalid fix queue request.")
        _, fixes = await self._open(principal, None)
        if raw.action:
            fixes.control(raw.action)
        return fixes.view(raw.limit)

    async def detail(self, principal: Principal, raw: object) -> dto.FixDetail:
        if not isinstance(raw, dto.FixRefParams):
            raise _invalid("Invalid fix.")
        _, fixes = await self._open(principal, None)
        item = fixes.history.items.get(raw.fix_id)
        if item is None:
            raise _invalid("Unknown fix.")
        return dto.FixDetail(item=item, diff=fixes.history.text(item.fix_id, "diff"),
                             answer=fixes.history.text(item.fix_id, "answer"))

    async def apply(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixRefParams):
            raise _invalid("Invalid fix.")
        _, fixes = await self._open(principal, None)
        try:
            _ = await fixes.apply(raw.fix_id)
        except ValueError as error:
            raise _invalid(str(error)) from error
        return fixes.view(200)

    async def discard(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixRefParams):
            raise _invalid("Invalid fix.")
        _, fixes = await self._open(principal, None)
        try:
            _ = fixes.discard(raw.fix_id)
        except ValueError as error:
            raise _invalid(str(error)) from error
        return fixes.view(200)

    async def _open(
        self, principal: Principal, session_id: str | None,
    ) -> tuple[ProjectAnalysis, FindingFixes]:
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        if session_id is not None:
            _ = require_session(resources, session_id)
        analysis = space.services.analysis(resources)
        analysis.start()
        return analysis, space.services.fixes(resources)


async def _chosen(
    analysis: ProjectAnalysis, session_id: str | None, choice: dto.FixChoice, limit: int,
) -> tuple[dto.FixTarget, ...]:
    """The findings of the filtered list, in its order, at most ``limit``."""
    chosen = FindingsFilter(choice.path.removeprefix("./").rstrip("/"), choice.rule,
                            choice.severity, choice.since_start, choice.extension)
    found: list[dto.FixTarget] = []
    after: int | None = None
    while len(found) < limit:
        part = await analysis.findings(session_id, chosen, after=after, limit=_PAGE)
        for marked in part.items:
            item, finding = marked.item, marked.item.finding
            found.append(dto.FixTarget(
                extension_id=item.extension_id, check_id=item.check_id, rule=finding.rule,
                path=finding.path, line=finding.line, message=finding.message,
                severity=finding.severity.value))
        if len(part.items) < _PAGE:
            break
        after = part.items[-1].position
    return tuple(found[:limit])
