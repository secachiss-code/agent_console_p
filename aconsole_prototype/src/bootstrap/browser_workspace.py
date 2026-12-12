"""Bind a selected project to persistent sessions and browser commands."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import final

from application.use_cases.create_session import CreateSession
from application.use_cases.read_app_snapshot import Principal, ProjectStream, capture
from bootstrap.app_config import AppConfig
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_gateway import catchup
from bootstrap.browser_sessions import BrowserSessions, require_session
from bootstrap.browser_terminal_profile import SessionHome
from bootstrap.extension_services import ExtensionServices
from bootstrap.feature_lifecycle import FeatureLifecycle
from bootstrap.project_lifecycle import ProjectLifecycle
from bootstrap.settings_lease import SettingsLease
from bootstrap.workspace_panels import read_panel
from bootstrap.workspace_services import WorkspaceServices
from contracts import browser_command_dto as browser_dto
from contracts import command_dto as dto
from contracts.snapshot_dto import NodeSnapshot, SessionSnapshot, SnapshotEnvelope
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.agent_profile_store import AgentProfileStore
from infrastructure.persistence.approval_rule_repository import remove_rule
from infrastructure.persistence.local_workspace import list_nodes, list_sessions
from infrastructure.persistence.project_db_registry import STATE_DB_NAME, ProjectDbRegistry
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.project_state_location import data_state_resolver, state_dir_for
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.session_profile_store import store_profile, stored_profile
from infrastructure.persistence.terminal_profile_store import session_profile
from infrastructure.persistence.worktree_preparer import DirectoryWorktreePreparer
from presentation.transport.event_ring import EventRing
from presentation.transport.ws_gateway import WsGateway
from presentation.transport.ws_gateway_dto import StreamSubscription


@dataclass(frozen=True, slots=True)
class _ProjectAccess:
    project_id: str
    actor_id: str

    @property
    def project_ids(self) -> frozenset[str]:
        return frozenset({self.project_id})


@final
class BrowserWorkspace:
    def __init__(
        self, project_id: str, root: Path, config: AppConfig, settings: SettingsLease,
        socket: WsGateway, extensions: ExtensionServices | None = None,
    ) -> None:
        """``root`` is passed in: a project opens before it enters the registry."""
        self._settings = settings
        self.project_id: str = project_id
        self._roots = ProjectRegistryStore(settings.connection)
        self._profiles = AgentProfileStore(settings.connection)
        self._ring = EventRing(1024, 2**20)
        self._stream = ProjectStream(project_id, config.epoch, self._ring)

        def resolver(_project_id: str) -> Path:
            return root / STATE_DB_NAME

        state_dir = state_dir_for(config.settings_path)
        registry = ProjectDbRegistry(
            resolver if state_dir is None else data_state_resolver(resolver, state_dir),
            Path(os.environ.get("XDG_RUNTIME_DIR") or "/dev/shm"),
        )
        self.projects = ProjectLifecycle(registry)
        self.sessions = BrowserSessions(
            project_id, settings, self.projects, self._stream, self._ring, socket)
        self.features = FeatureLifecycle({})
        self._create: CreateSession | None = None
        self._creating: set[asyncio.Task[SessionSnapshot]] = set()
        self._announced: set[str] = set()
        self.services = WorkspaceServices(
            project_id, self._roots, settings, state_dir,
            extensions or ExtensionServices(config, settings),
            lambda: socket.publish_notice("analysis.changed", project_id=project_id))

    def is_open(self) -> bool:
        return self.projects.is_active(self.project_id)

    async def close_before(self, deadline: float) -> None:
        try:
            if self._creating:
                left = deadline - asyncio.get_running_loop().time()
                _ = await asyncio.wait(tuple(self._creating), timeout=max(0.0, left))
            await self.services.close()
            await self.features.close_before(deadline)
        finally:
            await self.projects.close_before(deadline)

    async def snapshot(self, principal: Principal, _params: object) -> SnapshotEnvelope:
        resources = await self.projects.activate(self.project_id, principal)
        self.services.analysis(resources).start()
        _ = self.services.usage(resources)
        return await capture(self._stream, self)

    async def read_snapshot(self) -> tuple[tuple[SessionSnapshot, ...], tuple[NodeSnapshot, ...]]:
        resources = self.projects.get(self.project_id)
        if resources is None:
            raise RuntimeError("project was closed before reading its snapshot")
        return (
            list_sessions(resources.reads, self.project_id),
            list_nodes(resources.reads, self.project_id),
        )

    def events(self, _principal: Principal, params: object) -> dict[str, object]:
        return catchup(self._ring, self._stream.epoch, params)

    async def create_session(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.CreateSessionParams):
            raise _invalid("Invalid create session parameters")
        # A lost browser connection must not separate the commit from its event.
        task = asyncio.create_task(self._create_and_announce(principal, raw))
        self._creating.add(task)
        task.add_done_callback(self._creating.discard)
        return {"project_id": self.project_id, "session": await asyncio.shield(task)}

    async def _create_and_announce(
        self, principal: Principal, raw: dto.CreateSessionParams,
    ) -> SessionSnapshot:
        """A repeat announces a session whose event did not go out the first time."""
        async with self._stream.sequencer:
            resources = await self.projects.activate(self.project_id, principal)
            if self._create is None:
                uow = SqliteSessionCreateUnitOfWork(
                    self.project_id, resources.writer, DirectoryWorktreePreparer(),
                )
                self._create = CreateSession(uow, self._roots, self._profiles)
            session = await self._create.execute(
                _ProjectAccess(principal.project_id, principal.actor_id),
                raw.request_id, raw.title, raw.profile_id,
            )
            if session.session_id not in self._announced:
                self.sessions.publish("session.created", {"session": session})
                self._announced.add(session.session_id)
        return session

    async def terminal_home(
        self, principal: Principal, session_id: str, root: Path,
    ) -> SessionHome:
        """Agents of every session run in the project root and share its files."""
        resources = await self.projects.activate(self.project_id, principal)
        if require_session(resources, session_id).status is not SessionStatus.ACTIVE:
            raise _invalid("The session is archived.")
        project = self.project_id
        profile = (stored_profile(resources.reads, project, session_id)
                   or session_profile(self._settings.connection, project, session_id))

        async def remember(chosen: str) -> None:
            await resources.writer.submit(
                lambda connection: store_profile(connection, project, session_id, chosen))

        analysis = self.services.analysis(resources)
        return SessionHome(root, profile, remember, self.services.usage(resources),
                           lambda: analysis.begin_session(session_id), analysis.read)

    async def read_panel(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, browser_dto.WorkspacePanelParams):
            raise _invalid("Invalid workspace panel request.")
        resources = await self.projects.activate(self.project_id, principal)
        _ = require_session(resources, raw.session_id)
        return await read_panel(resources, principal, raw, self.services)

    async def remove_rule(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.RemoveApprovalRuleParams):
            raise _invalid("Invalid approval rule parameters")
        resources = await self.projects.activate(self.project_id, principal)
        _ = require_session(resources, raw.session_id)
        removed = await resources.writer.submit(
            lambda connection: remove_rule(connection, raw.session_id, raw.rule_id),
        )
        return {"session_id": raw.session_id, "rule_id": raw.rule_id, "removed": removed}

    async def subscribe(self, principal: Principal, raw: object) -> StreamSubscription:
        if not isinstance(raw, dto.StreamSubscribeParams) or not raw.session_id:
            raise _invalid("A session id is required to subscribe to a stream")
        resources = await self.projects.activate(self.project_id, principal)
        _ = require_session(resources, raw.session_id)
        return StreamSubscription(raw.session_id)

    async def activate_feature(self, principal: Principal, raw: object) -> object:
        if not isinstance(raw, dto.ActivateFeatureParams):
            raise _invalid("Invalid feature activation parameters")
        resources = await self.projects.activate(self.project_id, principal)
        session = require_session(resources, raw.session_id)
        if raw.profile_id is not None:
            self._profiles.ensure_allowed(raw.profile_id)
        return await self.features.activate(session, raw.feature)
