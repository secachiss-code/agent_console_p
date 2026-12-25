"""Connect the browser startup screen to the daemon's project lifecycle."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import LOCAL, BrowserAccess
from bootstrap.browser_analysis_rpc import AnalysisRpc
from bootstrap.browser_approval_rpc import ApprovalRpc
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_cache_rpc import CacheRpc
from bootstrap.browser_errors import SHUTTING_DOWN, busy
from bootstrap.browser_extension_rpc import ExtensionRpc
from bootstrap.browser_fix_rpc import FixRpc
from bootstrap.browser_fix_settings import FixSettingsRpc
from bootstrap.browser_gateway import browser_gateway, catchup
from bootstrap.browser_project_rpc import ProjectRpc
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_terminal import BrowserTerminals
from bootstrap.browser_terminal_profile import SessionHome
from bootstrap.browser_usage_rpc import UsageRpc
from bootstrap.browser_web_rpc import WebRpc
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.concept_rpc import ConceptRpc
from bootstrap.extension_services import ExtensionServices
from bootstrap.project_entry_dto import ProjectHooks
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_delivery_coordinator import coordinator
from contracts import browser_command_dto as browser_dto
from contracts import command_dto as dto
from contracts.snapshot_dto import AppSnapshot, SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.local_workspace import list_profiles
from infrastructure.runtime.execution_services import ExecutionServices
from infrastructure.web.chrome_profile import ChromeProfile
from infrastructure.web.companion_folder import CompanionFolder
from infrastructure.web.web_skills import skills_folder
from presentation.transport.event_ring import EventRing
from presentation.transport.rpc_router import Handler, RpcRouter

type WorkspaceOperation = Callable[[BrowserWorkspace, Principal, object], Awaitable[object]]


@final
class BrowserHome:
    def __init__(
        self, config: AppConfig, settings: SettingsLease, execution: ExecutionServices | None,
    ) -> None:
        self._config = config
        self._settings = settings
        self._empty_ring = EventRing(1, 4096)
        self._access = BrowserAccess(LOCAL, list_profiles(settings.connection))
        self._access.setup_enabled = True
        self._approvals = BrowserApprovals(settings)
        coordinator(settings).approvals = self._approvals
        self._terminals = BrowserTerminals(self._terminal_home, settings, execution,
                                           local=config.local_agents, approvals=self._approvals)
        self._extensions = ExtensionServices(
            config, settings, execution.profile if execution is not None else None)
        self._projects = BrowserProjects(
            config, settings, self._access,
            self._build,
            ProjectHooks(
                self._terminals.stop_sessions, self._terminals.busy,
                lambda project: self._socket.revoke(project),
                lambda: self._socket.publish_notice("project.changed", project_id=LOCAL)),
        )
        router = RpcRouter(self._projects.guard, self._refusal)
        ProjectRpc(self._projects, settings, self._access).register(router)
        router.register("app.snapshot", dto.AppSnapshotParams, self.snapshot)
        router.register("events.catchup", dto.CatchupParams, self.events)
        router.register("session.create", dto.CreateSessionParams,
                        self._bind(BrowserWorkspace.create_session))
        router.register("session.rename", browser_dto.RenameSessionParams,
                        self._bind(lambda space, who, raw: space.sessions.rename(who, raw)))
        router.register("session.archive", browser_dto.SessionRefParams, self._stopping(
            lambda space, who, raw: space.sessions.archive(who, raw), forget=False))
        router.register("session.restore", browser_dto.SessionRefParams,
                        self._bind(lambda space, who, raw: space.sessions.restore(who, raw)))
        router.register("session.delete", browser_dto.SessionRefParams, self._stopping(
            lambda space, who, raw: space.sessions.delete(who, raw), forget=True))
        router.register("approval.removeRule", dto.RemoveApprovalRuleParams,
                        self._bind(BrowserWorkspace.remove_rule))
        router.register("feature.activate", dto.ActivateFeatureParams,
                        self._bind(BrowserWorkspace.activate_feature))
        router.register("stream.subscribe", dto.StreamSubscribeParams,
                        self._bind(BrowserWorkspace.subscribe))
        self._terminals.register(router)
        ApprovalRpc(self._approvals).register(router)
        AnalysisRpc(self._projects).register(router)
        FixRpc(self._projects, settings).register(router)
        FixSettingsRpc(settings).register(router)
        ExtensionRpc(self._extensions, self._projects, settings).register(router)
        concepts = ConceptRpc(self._projects, settings)
        concepts.register(router)
        web = WebRpc(self._projects, settings, ChromeProfile(), self._address,
                     CompanionFolder(config.client_dir), skills=skills_folder())
        concepts.attach(web.queue)
        web.register(router)
        router.register("workspace.readPanel", browser_dto.WorkspacePanelParams,
                        self._bind(BrowserWorkspace.read_panel))
        UsageRpc(self._projects, settings).register(router)
        CacheRpc(self._projects, settings).register(router)
        self.gateway, self._socket = browser_gateway(
            config, router, self._access, pty_input=self._pty_input,
        )
        self._terminals.attach(self._socket)
        self.gateway.hook = self._approvals.hook
        self._approvals.queue.notify = lambda project: self._socket.publish_notice(
            "approval.changed", project_id=project)
        self._approvals.port = lambda: (endpoint := self.gateway.endpoint) and endpoint.port

    def _build(self, project: str, root: Path, epoch: str) -> BrowserWorkspace:
        return BrowserWorkspace(project, root, self._config, self._settings, self._socket,
                                self._extensions, epoch)

    def _address(self) -> str:
        endpoint = self.gateway.endpoint
        return endpoint.base_url if endpoint is not None else ""

    async def open_initial(self) -> None:
        self._extensions.upgrade_bundled()
        await self._projects.open_initial()

    def _bind(self, operation: WorkspaceOperation) -> Handler:
        async def route(principal: Principal, raw: object) -> object:
            return await operation(self._projects.entry(principal).workspace, principal, raw)

        return route

    def _stopping(self, operation: WorkspaceOperation, *, forget: bool) -> Handler:
        """Stop the session's CLI before ``operation`` changes or removes the session."""
        bound = self._bind(operation)

        async def route(principal: Principal, raw: object) -> object:
            if isinstance(raw, browser_dto.SessionRefParams):
                await self._terminals.stop_sessions(
                    principal.project_id, raw.session_id, forget=forget)
            result = bound(principal, raw)
            return await result if inspect.isawaitable(result) else result

        return route

    async def snapshot(self, principal: Principal, params: object) -> SnapshotEnvelope:
        if principal.project_id == LOCAL:
            return SnapshotEnvelope(
                epoch=self._config.epoch, snapshot=AppSnapshot(seq=0, sessions=(), nodes=()),
            )
        return await self._projects.entry(principal).workspace.snapshot(principal, params)

    def events(self, principal: Principal, params: object) -> dict[str, object]:
        if principal.project_id == LOCAL:
            return catchup(self._empty_ring, self._config.epoch, params)
        return self._projects.entry(principal).workspace.events(principal, params)

    async def _terminal_home(self, principal: Principal, session_id: str) -> SessionHome:
        entry = self._projects.entry(principal)
        return await entry.workspace.terminal_home(principal, session_id, entry.root)

    def stop_accepting(self) -> None:
        """Refuse every new command, terminal input and hook from now on."""
        self._projects.stopping = True
        self.gateway.stopping = True

    def _refusal(self) -> AconsoleError | None:
        return busy("AConsole is shutting down.", SHUTTING_DOWN) if self._projects.stopping \
            else None

    def _pty_input(self, principal: Principal, terminal: UUID, payload: bytes) -> None:
        if self._projects.stopping:
            raise busy("AConsole is shutting down.", SHUTTING_DOWN)
        self._terminals.write(principal, terminal, payload)

    def is_open(self) -> bool:
        return any(entry.admits for entry in self._projects.entries.values())

    async def close_before(self, deadline: float) -> None:
        """All projects close at once; the last usage reads leave time for the databases."""
        closing = asyncio.create_task(self._projects.close_before(deadline))
        try:
            await self._terminals.close_before(deadline)
        finally:
            try:
                await closing
            finally:
                await self._extensions.close()
