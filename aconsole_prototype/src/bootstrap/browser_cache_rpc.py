"""Browser commands of «Настройки → Кэширование»: read, change, clear the local cache.

The project is the one open in the principal's workspace; a project id is never
taken from the request. ``context_economy`` stays the switch of 0.2.26 and is
read and saved here too, so both places show one value.
"""

from __future__ import annotations

from typing import final

from application.use_cases.cache_policy import DEFAULTS, PolicyError
from application.use_cases.read_app_snapshot import Principal
from bootstrap import cache_policy_service as caching
from bootstrap.browser_errors import invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_sessions import require_session
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.settings_lease import SettingsLease
from contracts import cache_policy_dto as dto
from infrastructure.persistence.cache_policy_store import save_policy
from infrastructure.persistence.context_delivery_store import context_economy, set_context_economy
from infrastructure.persistence.project_db_registry import ProjectResources
from presentation.transport.rpc_router import RpcRouter


@final
class CacheRpc:
    def __init__(self, projects: BrowserProjects, settings: SettingsLease) -> None:
        self._projects = projects
        self._settings = settings

    def register(self, router: RpcRouter) -> None:
        router.register("cache.settings.read", dto.CacheSettingsReadParams, self.read)
        router.register("cache.settings.configure", dto.CacheSettingsConfigureParams,
                        self.configure)
        router.register("cache.local.clear", dto.CacheLocalClearParams, self.clear)

    async def read(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.CacheSettingsReadParams):
            raise invalid("Invalid caching settings request.")
        space, resources = await self._open(principal, raw.session_id)
        return await self._answer(space, resources)

    async def configure(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.CacheSettingsConfigureParams):
            raise invalid("Invalid caching settings.")
        space, resources = await self._open(principal, raw.session_id)
        try:
            saved = save_policy(self._settings.connection, space.project_id, raw.policy,
                                raw.expected_rev)
        except PolicyError as error:
            raise invalid(str(error)) from error
        if raw.context_economy is not None:
            set_context_economy(self._settings.connection, space.project_id, raw.context_economy)
        caching.apply_local(resources.cache, saved)
        return await self._answer(space, resources)

    async def clear(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.CacheLocalClearParams):
            raise invalid("Invalid request.")
        _, resources = await self._open(principal, raw.session_id)
        removed = resources.cache.clear()
        return {"removed": removed, "local": resources.cache.stats()}

    async def _answer(
        self, space: BrowserWorkspace, resources: ProjectResources,
    ) -> dict[str, object]:
        chosen = caching.policy(self._settings, space.project_id)
        caching.apply_local(resources.cache, chosen)
        return {
            "project_id": space.project_id, "rev": chosen.rev, "policy": chosen,
            "defaults": DEFAULTS,
            "context_economy": context_economy(self._settings.connection, space.project_id),
            "profiles": await caching.profiles_view(self._settings, resources.reads,
                                                    space.project_id),
            "local": resources.cache.stats(),
        }

    async def _open(
        self, principal: Principal, session_id: str,
    ) -> tuple[BrowserWorkspace, ProjectResources]:
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        _ = require_session(resources, session_id)
        return space, resources
