"""Connect the browser startup screen to the daemon's project lifecycle."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_analysis_rpc import AnalysisRpc
from bootstrap.browser_approval_rpc import ApprovalRpc
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_extension_rpc import ExtensionRpc
from bootstrap.browser_gateway import browser_gateway, catchup
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_terminal import BrowserTerminals
from bootstrap.browser_terminal_profile import SessionHome
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.extension_services import ExtensionServices
from bootstrap.settings_lease import SettingsLease
from contracts import browser_command_dto as browser_dto
from contracts import command_dto as dto
from contracts.snapshot_dto import AppSnapshot, SnapshotEnvelope
from infrastructure.persistence.local_workspace import list_profiles
from infrastructure.runtime.execution_services import ExecutionServices
from presentation.transport.event_ring import EventRing
from presentation.transport.rpc_router import Handler, RpcRouter

type WorkspaceOperation = Callable[[BrowserWorkspace, Principal, object], Awaitable[object]]

_LOCAL = "local"


@final
class BrowserHome:
    def __init__(
        self, config: AppConfig, settings: SettingsLease, execution: ExecutionServices | None,
    ) -> None:
        self._config = config
        self._settings = settings
        self._empty_ring = EventRing(1, 4096)
        self._access = BrowserAccess(_LOCAL, list_profiles(settings.connection))
        self._access.setup_enabled = True
        self._approvals = BrowserApprovals(settings)
        self._terminals = BrowserTerminals(self._terminal_home, settings, execution,
                                           local=config.local_agents, approvals=self._approvals)
        self._extensions = ExtensionServices(
            config, settings, execution.profile if execution is not None else None)
        self._projects = BrowserProjects(
            config, settings, self._access,
            lambda project, root: BrowserWorkspace(
                project, root, config, settings, self._socket, self._extensions),
            self._terminals.stop_sessions,
        )
        router = RpcRouter()
        router.register("workspace.open", browser_dto.OpenWorkspaceParams, self._projects.open)
        router.register("profile.register", browser_dto.RegisterProfileParams,
                        self._projects.register_profile)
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
        router.register("project.list", None, self._projects.list)
        router.register("project.forget", browser_dto.ForgetProjectParams, self._projects.forget)
        router.register("approval.removeRule", dto.RemoveApprovalRuleParams,
                        self._bind(BrowserWorkspace.remove_rule))
        router.register("feature.activate", dto.ActivateFeatureParams,
                        self._bind(BrowserWorkspace.activate_feature))
        router.register("stream.subscribe", dto.StreamSubscribeParams,
                        self._bind(BrowserWorkspace.subscribe))
        self._terminals.register(router)
        ApprovalRpc(self._approvals).register(router)
        AnalysisRpc(self._projects).register(router)
        ExtensionRpc(self._extensions, self._projects, settings).register(router)
        router.register("workspace.readPanel", browser_dto.WorkspacePanelParams,
                        self._bind(BrowserWorkspace.read_panel))
        self.gateway, self._socket = browser_gateway(
            config, router, self._access, pty_input=self._terminals.write,
        )
        self._terminals.attach(self._socket)
        self.gateway.hook = self._approvals.hook
        self._approvals.queue.notify = lambda project: self._socket.publish_notice(
            "approval.changed", project_id=project)
        self._approvals.port = lambda: (endpoint := self.gateway.endpoint) and endpoint.port
        self._projects.select_initial()

    def _bind(self, operation: WorkspaceOperation) -> Handler:
        async def route(principal: Principal, raw: object) -> object:
            self._projects.authorize(principal)
            if self._projects.workspace is None:
                raise _invalid("Open a project folder first.")
            return await operation(self._projects.workspace, principal, raw)

        return route

    def _stopping(self, operation: WorkspaceOperation, *, forget: bool) -> Handler:
        """Stop the session's CLI before ``operation`` changes or removes the session."""
        bound = self._bind(operation)

        async def route(principal: Principal, raw: object) -> object:
            self._projects.authorize(principal)
            if isinstance(raw, browser_dto.SessionRefParams):
                await self._terminals.stop_sessions(
                    principal.project_id, raw.session_id, forget=forget)
            result = bound(principal, raw)
            return await result if inspect.isawaitable(result) else result

        return route

    async def snapshot(self, principal: Principal, params: object) -> SnapshotEnvelope:
        self._projects.authorize(principal)
        if self._projects.workspace is None:
            return SnapshotEnvelope(
                epoch=self._config.epoch, snapshot=AppSnapshot(seq=0, sessions=(), nodes=()),
            )
        return await self._projects.workspace.snapshot(principal, params)

    def events(self, principal: Principal, params: object) -> dict[str, object]:
        self._projects.authorize(principal)
        if self._projects.workspace is None:
            return catchup(self._empty_ring, self._config.epoch, params)
        return self._projects.workspace.events(principal, params)

    async def _terminal_home(self, principal: Principal, session_id: str) -> SessionHome:
        self._projects.authorize(principal)
        if self._projects.workspace is None or self._access.project_root is None:
            raise _invalid("Open a project folder first.")
        return await self._projects.workspace.terminal_home(
            principal, session_id, Path(self._access.project_root))

    def is_open(self) -> bool:
        return self._projects.workspace is not None and self._projects.workspace.is_open()

    async def close_before(self, deadline: float) -> None:
        try:
            await self._terminals.close_before(deadline)
        finally:
            try:
                await self._projects.close_before(deadline)
            finally:
                await self._extensions.close()
