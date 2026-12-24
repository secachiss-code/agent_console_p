"""Browser commands that read the project state or ask for a check."""

from __future__ import annotations

from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_sessions import require_session
from bootstrap.project_analysis import ProjectAnalysis
from contracts import analysis_command_dto as dto
from contracts import finding_group_dto as group_dto
from contracts import project_state_dto as state
from presentation.transport.rpc_router import RpcRouter


@final
class AnalysisRpc:
    def __init__(self, projects: BrowserProjects) -> None:
        self._projects = projects

    def register(self, router: RpcRouter) -> None:
        router.register("analysis.status", dto.AnalysisStatusParams, self.status)
        router.register("analysis.findings", dto.AnalysisFindingsParams, self.findings)
        router.register("analysis.runs", dto.AnalysisRunsParams, self.runs)
        router.register("analysis.groups", dto.AnalysisGroupsParams, self.groups)
        router.register("analysis.snippet", dto.AnalysisSnippetParams, self.snippet)
        router.register("analysis.fileContext", dto.AnalysisFileParams, self.file_context)
        router.register("analysis.run", dto.AnalysisRunParams, self.run)
        router.register("analysis.resetBaseline", dto.AnalysisBaselineParams, self.reset)

    async def status(self, principal: Principal, raw: object) -> state.ProjectStatus:
        if not isinstance(raw, dto.AnalysisStatusParams):
            raise _invalid("Invalid status request.")
        return await (await self._open(principal, raw.session_id)).read.status(raw.session_id)

    async def findings(self, principal: Principal, raw: object) -> state.FindingsPage:
        if not isinstance(raw, dto.AnalysisFindingsParams):
            raise _invalid("Invalid findings request.")
        analysis = await self._open(principal, raw.session_id)
        return await analysis.read.findings(raw.session_id, state.FindingsQuery(
            path=raw.path, rule=raw.rule, severity=raw.severity, extension=raw.extension,
            since_start=raw.since_start, check_id=raw.check_id, search=raw.search,
            role=raw.role, limit=raw.limit, cursor=raw.cursor))

    async def groups(self, principal: Principal, raw: object) -> group_dto.GroupsPage:
        if not isinstance(raw, dto.AnalysisGroupsParams):
            raise _invalid("Invalid groups request.")
        analysis = await self._open(principal, raw.session_id)
        return await analysis.read.groups(raw.session_id, group_dto.GroupsQuery(
            group_by=raw.group_by, parent=raw.parent, path=raw.path, rule=raw.rule,
            severity=raw.severity, extension=raw.extension, check_id=raw.check_id,
            search=raw.search, since_start=raw.since_start, role=raw.role, limit=raw.limit,
            cursor=raw.cursor))

    async def snippet(self, principal: Principal, raw: object) -> group_dto.Snippet:
        if not isinstance(raw, dto.AnalysisSnippetParams) or raw.line < 1:
            raise _invalid("Invalid snippet request.")
        analysis = await self._open(principal, raw.session_id)
        return await analysis.snippet(group_dto.SnippetQuery(
            path=raw.path, line=raw.line, digest=raw.digest))

    async def runs(self, principal: Principal, raw: object) -> state.RunsPage:
        if not isinstance(raw, dto.AnalysisRunsParams):
            raise _invalid("Invalid runs request.")
        analysis = await self._open(principal, raw.session_id)
        return await analysis.read.runs(raw.session_id, state.RunsQuery(
            run_id=raw.run_id, failed=raw.failed, limit=raw.limit, cursor=raw.cursor))

    async def file_context(self, principal: Principal, raw: object) -> state.FileContext:
        if not isinstance(raw, dto.AnalysisFileParams):
            raise _invalid("Invalid file request.")
        analysis = await self._open(principal, raw.session_id)
        return await analysis.read.file_context(raw.session_id, state.FileQuery(path=raw.path))

    async def run(self, principal: Principal, raw: object) -> state.ProjectStatus:
        if not isinstance(raw, dto.AnalysisRunParams):
            raise _invalid("Invalid check.")
        analysis = await self._open(principal, None)
        key = raw.extension_id, raw.check_id
        if key not in analysis.queue.checks:
            raise _invalid("Enable this check for the project first.")
        await analysis.queue.request(key)
        return await analysis.read.status(None)

    async def reset(self, principal: Principal, raw: object) -> state.ProjectStatus:
        if not isinstance(raw, dto.AnalysisBaselineParams):
            raise _invalid("Invalid session.")
        analysis = await self._open(principal, raw.session_id)
        await analysis.begin_session(raw.session_id, reset=True)
        return await analysis.read.status(raw.session_id)

    async def _open(self, principal: Principal, session_id: str | None) -> ProjectAnalysis:
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        if session_id is not None:
            _ = require_session(resources, session_id)
        analysis = space.services.analysis(resources)
        analysis.start()
        return analysis
