"""Bind a selected project to persistent sessions and browser commands."""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import final

import msgspec

from application.use_cases.create_session import CreateSession
from application.use_cases.read_app_snapshot import Principal, ProjectStream, capture
from bootstrap.app_config import AppConfig
from bootstrap.browser_gateway import catchup
from bootstrap.feature_lifecycle import FeatureLifecycle
from bootstrap.project_lifecycle import ProjectLifecycle
from bootstrap.settings_lease import SettingsLease
from bootstrap.workspace_panels import read_panel
from bootstrap.workspace_services import WorkspaceServices
from contracts import command_dto as dto
from contracts.snapshot_dto import NodeSnapshot, SessionSnapshot, SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.agent_profile_store import AgentProfileStore
from infrastructure.persistence.approval_rule_repository import remove_rule
from infrastructure.persistence.browser_session_store import (
    delete_session,
    set_status,
    set_title,
)
from infrastructure.persistence.local_workspace import (
    list_nodes,
    list_sessions,
)
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
    state_path_resolver,
)
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.project_state_location import (
    data_state_resolver,
    state_dir_for,
)
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.session_repository import load_session
from infrastructure.persistence.terminal_profile_store import forget_profile, save_profile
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
        self, project_id: str, config: AppConfig, settings: SettingsLease, socket: WsGateway,
    ) -> None:
        self._socket = socket
        self._settings = settings
        self.project_id: str = project_id
        self._roots = ProjectRegistryStore(settings.connection)
        self._profiles = AgentProfileStore(settings.connection)
        self._ring = EventRing(1024, 2**20)
        self._stream = ProjectStream(project_id, config.epoch, self._ring)
        resolver = state_path_resolver(self._roots, _ProjectAccess(project_id, ""))
        state_dir = state_dir_for(config.settings_path)
        if state_dir is not None:
            resolver = data_state_resolver(resolver, state_dir)
        registry = ProjectDbRegistry(
            resolver,
            Path(os.environ.get("XDG_RUNTIME_DIR") or "/dev/shm"),
        )
        self.projects = ProjectLifecycle(registry)
        self.features = FeatureLifecycle({})
        self._create: CreateSession | None = None
        self.services = WorkspaceServices(project_id, self._roots, settings)

    def is_open(self) -> bool:
        return self.projects.is_active(self.project_id)

    async def close_before(self, deadline: float) -> None:
        try:
            await self.services.close()
            await self.features.close_before(deadline)
        finally:
            await self.projects.close_before(deadline)

    async def snapshot(self, principal: Principal, _params: object) -> SnapshotEnvelope:
        resources = await self.projects.activate(self.project_id, principal)
        _ = self.services.indexer(resources).refresh()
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
        async with self._stream.sequencer:
            resources = await self.projects.activate(self.project_id, principal)
            if self._create is None:
                uow = SqliteSessionCreateUnitOfWork(
                    self.project_id, resources.writer, DirectoryWorktreePreparer(),
                )
                self._create = CreateSession(uow, self._roots, self._profiles)
            existing = list_sessions(resources.reads, self.project_id)
            session = await self._create.execute(
                _ProjectAccess(principal.project_id, principal.actor_id),
                raw.request_id, raw.title, raw.profile_id,
            )
            if all(row.session_id != session.session_id for row in existing):
                with self._settings.connection as settings:
                    save_profile(settings, self.project_id, session.session_id, raw.profile_id)
                body = msgspec.json.encode({"project_id": self.project_id, "session": session})
                event = self._ring.append("session.created", body.decode())
                _ = self._socket.publish_event(event, project_id=self.project_id, session_id=None)
        return {"project_id": self.project_id, "session": session}

    async def rename_session(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.RenameSessionParams):
            raise _invalid("Invalid rename parameters")
        title = raw.title.strip()
        if not title or len(title) > 120 or not title.isprintable():
            raise _invalid("Enter a session title between 1 and 120 characters.")
        project = self.project_id
        return await self._update(
            principal, raw.session_id, "session.renamed", {"title": title},
            lambda connection: set_title(connection, project, raw.session_id, title),
        )

    async def archive_session(self, principal: Principal, raw: object) -> dict[str, object]:
        return await self._set_status(principal, raw, "archived", "session.archived")

    async def restore_session(self, principal: Principal, raw: object) -> dict[str, object]:
        return await self._set_status(principal, raw, "active", "session.restored")

    async def delete_session(self, principal: Principal, raw: object) -> dict[str, object]:
        """Remove the session row, its approvals and handovers, and its own directory."""
        if not isinstance(raw, dto.SessionRefParams):
            raise _invalid("Invalid delete parameters")
        project, session_id = self.project_id, raw.session_id
        async with self._stream.sequencer:
            resources = await self.projects.activate(project, principal)
            session = _require_session(resources, session_id)
            await resources.writer.submit(
                lambda connection: delete_session(connection, project, session_id),
            )
            with self._settings.connection as settings:
                forget_profile(settings, project, session_id)
            folder = Path(session.worktree_path)
            if folder.name == session_id and folder.parent.name == "worktrees":
                shutil.rmtree(folder, ignore_errors=True)
            self._publish("session.deleted", {"session_id": session_id})
        return {"project_id": project, "session_id": session_id, "deleted": True}

    async def _set_status(
        self, principal: Principal, raw: object, status: str, event: str,
    ) -> dict[str, object]:
        if not isinstance(raw, dto.SessionRefParams):
            raise _invalid("Invalid session parameters")
        project = self.project_id
        return await self._update(
            principal, raw.session_id, event, {"status": status},
            lambda connection: set_status(connection, project, raw.session_id, status),
        )

    async def _update(
        self, principal: Principal, session_id: str, event: str, fields: dict[str, object],
        change: Callable[[sqlite3.Connection], None],
    ) -> dict[str, object]:
        async with self._stream.sequencer:
            resources = await self.projects.activate(self.project_id, principal)
            _ = _require_session(resources, session_id)
            await resources.writer.submit(change)
            self._publish(event, {"session_id": session_id, **fields})
        return {"project_id": self.project_id, "session_id": session_id, **fields}

    def _publish(self, kind: str, data: dict[str, object]) -> None:
        body = msgspec.json.encode({"project_id": self.project_id, **data})
        event = self._ring.append(kind, body.decode())
        _ = self._socket.publish_event(event, project_id=self.project_id, session_id=None)

    async def check_terminal_session(self, principal: Principal, session_id: str) -> None:
        resources = await self.projects.activate(self.project_id, principal)
        if _require_session(resources, session_id).status is not SessionStatus.ACTIVE:
            raise _invalid("The session is archived.")

    async def read_panel(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.WorkspacePanelParams):
            raise _invalid("Invalid workspace panel request.")
        resources = await self.projects.activate(self.project_id, principal)
        _ = _require_session(resources, raw.session_id)
        return await read_panel(resources, principal, raw, self.services)

    async def remove_rule(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.RemoveApprovalRuleParams):
            raise _invalid("Invalid approval rule parameters")
        resources = await self.projects.activate(self.project_id, principal)
        _ = _require_session(resources, raw.session_id)
        removed = await resources.writer.submit(
            lambda connection: remove_rule(connection, raw.session_id, raw.rule_id),
        )
        return {"session_id": raw.session_id, "rule_id": raw.rule_id, "removed": removed}

    async def subscribe(self, principal: Principal, raw: object) -> StreamSubscription:
        if not isinstance(raw, dto.StreamSubscribeParams) or not raw.session_id:
            raise _invalid("A session id is required to subscribe to a stream")
        resources = await self.projects.activate(self.project_id, principal)
        _ = _require_session(resources, raw.session_id)
        return StreamSubscription(raw.session_id)

    async def activate_feature(self, principal: Principal, raw: object) -> object:
        if not isinstance(raw, dto.ActivateFeatureParams):
            raise _invalid("Invalid feature activation parameters")
        resources = await self.projects.activate(self.project_id, principal)
        session = _require_session(resources, raw.session_id)
        if raw.profile_id is not None:
            self._profiles.ensure_allowed(raw.profile_id)
        return await self.features.activate(session, raw.feature)


def _require_session(resources: ProjectResources, session_id: str) -> WorkSession:
    with resources.reads.connection() as conn:
        session = load_session(conn, resources.project_id, session_id)
    if session is None:
        raise _invalid("Session is not registered in this project")
    return session


def _invalid(message: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS, category=ErrorCategory.VALIDATION, message=message,
    )
