"""Connect the browser startup screen to the daemon's project lifecycle."""

from __future__ import annotations

import asyncio
import inspect
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_approval_rpc import ApprovalRpc
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_gateway import browser_gateway, catchup
from bootstrap.browser_terminal import BrowserTerminals
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.settings_lease import SettingsLease
from contracts import command_dto as dto
from contracts.snapshot_dto import AppSnapshot, SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.browser_setup_store import (
    hide_project,
    insert_profile,
    list_projects,
    save_selection,
    selected_root,
)
from infrastructure.persistence.local_workspace import list_profiles, register_root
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
        self._workspace: BrowserWorkspace | None = None
        self._pending = asyncio.Lock()
        self._empty_ring = EventRing(1, 4096)
        self._access = BrowserAccess(_LOCAL, list_profiles(settings.connection))
        self._access.setup_enabled = True
        self._approvals = BrowserApprovals(settings)
        self._terminals = BrowserTerminals(self._terminal_root, settings, execution,
                                           local=config.local_agents, approvals=self._approvals)
        router = RpcRouter()
        router.register("workspace.open", dto.OpenWorkspaceParams, self.open)
        router.register("profile.register", dto.RegisterProfileParams, self.register_profile)
        router.register("app.snapshot", dto.AppSnapshotParams, self.snapshot)
        router.register("events.catchup", dto.CatchupParams, self.events)
        router.register("session.create", dto.CreateSessionParams,
                        self._bind(BrowserWorkspace.create_session))
        router.register("session.rename", dto.RenameSessionParams,
                        self._bind(BrowserWorkspace.rename_session))
        router.register("session.archive", dto.SessionRefParams, self._stopping(
            BrowserWorkspace.archive_session, forget=False))
        router.register("session.restore", dto.SessionRefParams,
                        self._bind(BrowserWorkspace.restore_session))
        router.register("session.delete", dto.SessionRefParams, self._stopping(
            BrowserWorkspace.delete_session, forget=True))
        router.register("project.list", None, self.list_projects)
        router.register("project.forget", dto.ForgetProjectParams, self.forget_project)
        router.register("approval.removeRule", dto.RemoveApprovalRuleParams,
                        self._bind(BrowserWorkspace.remove_rule))
        router.register("feature.activate", dto.ActivateFeatureParams,
                        self._bind(BrowserWorkspace.activate_feature))
        router.register("stream.subscribe", dto.StreamSubscribeParams,
                        self._bind(BrowserWorkspace.subscribe))
        self._terminals.register(router)
        ApprovalRpc(self._approvals).register(router)
        router.register("workspace.readPanel", dto.WorkspacePanelParams,
                        self._bind(BrowserWorkspace.read_panel))
        self.gateway, self._socket = browser_gateway(
            config, router, self._access, pty_input=self._terminals.write,
        )
        self._terminals.attach(self._socket)
        self.gateway.hook = self._approvals.hook
        self._approvals.port = lambda: (endpoint := self.gateway.endpoint) and endpoint.port
        root = config.project_root or selected_root(settings.connection)
        if root is not None:
            try:
                root = _path(str(root), directory=True)
            except AconsoleError:
                if config.project_root is not None:
                    raise
            else:
                with settings.connection:
                    self._select(root)

    def _select(self, root: Path) -> None:
        project_id = register_root(self._settings.connection, root, self._config.settings_path)
        self._workspace = BrowserWorkspace(project_id, self._config, self._settings, self._socket)
        self._access.project_id = project_id
        self._access.project_root = str(root)

    def _authorize(self, principal: Principal) -> None:
        if principal.project_id != self._access.project_id:
            raise AconsoleError(
                ErrorCode.INGEST_UNAUTHORIZED, ErrorCategory.SECURITY,
                "Project selection changed. Reload this page.",
            )

    def _bind(self, operation: WorkspaceOperation) -> Handler:
        async def route(principal: Principal, raw: object) -> object:
            self._authorize(principal)
            if self._workspace is None:
                raise _invalid("Open a project folder first.")
            return await operation(self._workspace, principal, raw)

        return route

    def _stopping(self, operation: WorkspaceOperation, *, forget: bool) -> Handler:
        """Stop the session's CLI before ``operation`` changes or removes the session."""
        bound = self._bind(operation)

        async def route(principal: Principal, raw: object) -> object:
            self._authorize(principal)
            if isinstance(raw, dto.SessionRefParams):
                await self._terminals.stop_sessions(
                    principal.project_id, raw.session_id, forget=forget)
            result = bound(principal, raw)
            return await result if inspect.isawaitable(result) else result

        return route

    def list_projects(self, principal: Principal, _raw: object) -> list[dict[str, object]]:
        self._authorize(principal)
        return [
            {"project_id": project, "name": name, "root": root, "last_opened_ms": opened,
             "current": project == self._access.project_id, "exists": Path(root).is_dir()}
            for project, name, root, opened in list_projects(self._settings.connection)
        ]

    def forget_project(self, principal: Principal, raw: object) -> dict[str, object]:
        """Hide a project from the switcher; its state database stays on disk."""
        self._authorize(principal)
        if not isinstance(raw, dto.ForgetProjectParams):
            raise _invalid("Invalid project.")
        if raw.root == self._access.project_root:
            raise _invalid("Switch to another project before removing this one from the list.")
        with self._settings.connection as settings:
            hide_project(settings, raw.root)
        return {"root": raw.root, "forgotten": True}

    async def open(self, principal: Principal, raw: object) -> dict[str, str]:
        if not isinstance(raw, dto.OpenWorkspaceParams):
            raise _invalid("Invalid project folder.")
        root = _path(raw.root, directory=True)
        async with self._pending:
            self._authorize(principal)
            if self._workspace is not None:
                if self._access.project_root == str(root):
                    return {"project_id": self._workspace.project_id}
                previous = self._workspace
                await self._terminals.stop_sessions(previous.project_id)
                self._workspace = None
                await previous.close_before(asyncio.get_running_loop().time() + 5.0)
            with self._settings.connection as settings:
                project_id = register_root(settings, root, self._config.settings_path)
                workspace = BrowserWorkspace(project_id, self._config, self._settings, self._socket)
                try:
                    _ = await workspace.projects.activate(project_id, Principal(project_id))
                    save_selection(settings, root)
                    settings.commit()
                except Exception as error:
                    await workspace.projects.deactivate(project_id)
                    raise _invalid(f"Could not open project: {error}") from error
            self._workspace = workspace
            self._access.project_id = project_id
            self._access.project_root = str(root)
            return {"project_id": project_id}

    def register_profile(self, principal: Principal, raw: object) -> dict[str, str]:
        self._authorize(principal)
        if not isinstance(raw, dto.RegisterProfileParams) or self._workspace is None:
            raise _invalid("Open a project folder first.")
        name = raw.name.strip()
        if not name or len(name) > 80 or not name.isprintable():
            raise _invalid("Enter a profile name between 1 and 80 characters.")
        executable = _path(raw.executable, directory=False)
        with self._settings.connection as settings:
            if not insert_profile(settings, name, executable):
                raise _invalid("A profile with this name already exists.")
        self._access.profiles = list_profiles(self._settings.connection)
        return {"profile_id": name}

    async def snapshot(self, principal: Principal, params: object) -> SnapshotEnvelope:
        self._authorize(principal)
        if self._workspace is None:
            return SnapshotEnvelope(
                epoch=self._config.epoch, snapshot=AppSnapshot(seq=0, sessions=(), nodes=()),
            )
        return await self._workspace.snapshot(principal, params)

    def events(self, principal: Principal, params: object) -> dict[str, object]:
        self._authorize(principal)
        if self._workspace is None:
            return catchup(self._empty_ring, self._config.epoch, params)
        return self._workspace.events(principal, params)

    async def _terminal_root(self, principal: Principal, session_id: str) -> Path:
        self._authorize(principal)
        if self._workspace is None or self._access.project_root is None:
            raise _invalid("Open a project folder first.")
        await self._workspace.check_terminal_session(principal, session_id)
        return Path(self._access.project_root)

    def is_open(self) -> bool:
        return self._workspace is not None and self._workspace.is_open()

    async def close_before(self, deadline: float) -> None:
        try:
            await self._terminals.close_before(deadline)
        finally:
            if self._workspace is not None:
                await self._workspace.close_before(deadline)


def _path(text: str, *, directory: bool) -> Path:
    try:
        path = Path(text.strip()).expanduser()
        if not path.is_absolute():
            raise ValueError
        path = path.resolve(strict=True)
    except (OSError, ValueError) as error:
        raise _invalid(
            "Enter an existing absolute path on the machine running AConsole.",
        ) from error
    if directory and not path.is_dir():
        raise _invalid("The project path must be a folder.")
    if not directory and (not path.is_file() or not os.access(path, os.X_OK)):
        raise _invalid("The agent path must be an executable file.")
    return path


def _invalid(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message)
