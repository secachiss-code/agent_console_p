"""Browser commands that read saved token usage: ``usage.read`` and ``usage.events``."""

from __future__ import annotations

from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_sessions import require_session
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.settings_lease import SettingsLease
from bootstrap.usage_report_service import read_events, read_usage
from contracts import usage_command_dto as dto
from infrastructure.persistence.context_delivery_store import context_economy, set_context_economy
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.quota_snapshot_store import quota_report
from presentation.transport.rpc_router import RpcRouter


@final
class UsageRpc:
    def __init__(self, projects: BrowserProjects, settings: SettingsLease) -> None:
        self._projects = projects
        self._settings = settings

    def register(self, router: RpcRouter) -> None:
        router.register("usage.read", dto.UsageReadParams, self.read)
        router.register("usage.events", dto.UsageEventsParams, self.events)
        router.register("usage.configure", dto.UsageConfigureParams, self.configure)

    async def read(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.UsageReadParams):
            raise invalid("Invalid token usage request.")
        space, resources = await self._open(principal, raw.session_id)
        report = await read_usage(resources, space.services, raw)
        report["quota"] = quota_report(self._settings.connection)
        report["settings"] = {
            "context_economy": context_economy(self._settings.connection, space.project_id)}
        if raw.scope != "all":
            report["local_cache"] = resources.cache.stats()
        return report

    async def configure(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.UsageConfigureParams):
            raise invalid("Invalid setting.")
        space, _ = await self._open(principal, raw.session_id)
        set_context_economy(self._settings.connection, space.project_id, raw.context_economy)
        return {"context_economy": context_economy(self._settings.connection, space.project_id)}

    async def events(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.UsageEventsParams):
            raise invalid("Invalid token usage request.")
        space, resources = await self._open(principal, raw.session_id)
        return await read_events(resources, space.services, raw)

    async def _open(
        self, principal: Principal, session_id: str,
    ) -> tuple[BrowserWorkspace, ProjectResources]:
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        _ = require_session(resources, session_id)
        return space, resources
