"""Rename, archive, restore and delete the sessions of the open project."""

from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec

from application.use_cases.read_app_snapshot import Principal, ProjectStream
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.project_lifecycle import ProjectLifecycle
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_delivery_coordinator import coordinator
from contracts import browser_command_dto as dto
from domain.entities.work_session import WorkSession
from infrastructure.agents.dialog_state import forget_dialogs as forget_agent_dialogs
from infrastructure.persistence.browser_session_store import (
    delete_session,
    set_status,
    set_title,
)
from infrastructure.persistence.local_workspace import list_profiles, list_sessions
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.session_repository import load_session
from infrastructure.persistence.terminal_profile_store import forget_profile
from infrastructure.persistence.web_session_store import adopt, forget_dialogs
from presentation.transport.event_ring import EventRing
from presentation.transport.ws_gateway import WsGateway

_LOG = logging.getLogger(__name__)


@final
class BrowserSessions:
    def __init__(
        self, project_id: str, settings: SettingsLease, projects: ProjectLifecycle,
        stream: ProjectStream, ring: EventRing, socket: WsGateway,
    ) -> None:
        self._project_id = project_id
        self._settings = settings
        self._projects = projects
        self._stream = stream
        self._ring = ring
        self._socket = socket

    async def rename(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.RenameSessionParams):
            raise _invalid("Invalid rename parameters")
        title = raw.title.strip()
        if not title or len(title) > 120 or not title.isprintable():
            raise _invalid("Enter a session title between 1 and 120 characters.")
        project = self._project_id
        return await self._update(
            principal, raw.session_id, "session.renamed", {"title": title},
            lambda connection: set_title(connection, project, raw.session_id, title),
        )

    async def archive(self, principal: Principal, raw: object) -> dict[str, object]:
        return await self._set_status(principal, raw, "archived", "session.archived")

    async def restore(self, principal: Principal, raw: object) -> dict[str, object]:
        return await self._set_status(principal, raw, "active", "session.restored")

    async def delete(self, principal: Principal, raw: object) -> dict[str, object]:
        """Remove the session, its approvals, handovers, web dialogs and its own directory."""
        if not isinstance(raw, dto.SessionRefParams):
            raise _invalid("Invalid delete parameters")
        project, session_id = self._project_id, raw.session_id
        async with self._stream.sequencer:
            resources = await self._projects.activate(project, principal)
            session = require_session(resources, session_id)
            async with coordinator(self._settings).lock():
                if not await resources.writer.submit(
                    lambda connection: forget_dialogs(connection, session_id)
                    and delete_session(connection, project, session_id) is None,
                ):
                    raise _invalid("AConsole не знает, ушёл ли последний вопрос на сайт: сверьте "
                                   + "его в диалоге Web, затем удалите сессию.")
            with self._settings.connection as settings:
                forget_profile(settings, project, session_id)
                profiles = list_profiles(settings)
            if self._settings.path is not None:
                await asyncio.to_thread(
                    forget_agent_dialogs, self._settings.path, project, session_id, profiles)
            folder = Path(session.worktree_path)
            if folder.name == session_id and folder.parent.name == "worktrees":
                await asyncio.to_thread(_remove_folder, folder)
            self.publish("session.deleted", {"session_id": session_id})
        return {"project_id": project, "session_id": session_id, "deleted": True}

    async def adopt_web(self, resources: ProjectResources, root: Path) -> None:
        """Dialogs from before Web sessions get them; the project opens even if this fails."""
        project = self._project_id
        try:
            async with self._stream.sequencer:
                made = await resources.writer.submit(
                    lambda connection: adopt(connection, project, root))
                for session in list_sessions(resources.reads, project) if made else ():
                    if session.session_id in made:
                        self.publish("session.created", {"session": session})
        except sqlite3.Error:
            _LOG.exception("web dialogs of project %s got no sessions", project)

    async def _set_status(
        self, principal: Principal, raw: object, status: str, event: str,
    ) -> dict[str, object]:
        if not isinstance(raw, dto.SessionRefParams):
            raise _invalid("Invalid session parameters")
        project = self._project_id
        return await self._update(
            principal, raw.session_id, event, {"status": status},
            lambda connection: set_status(connection, project, raw.session_id, status),
        )

    async def _update(
        self, principal: Principal, session_id: str, event: str, fields: dict[str, object],
        change: Callable[[sqlite3.Connection], None],
    ) -> dict[str, object]:
        async with self._stream.sequencer:
            resources = await self._projects.activate(self._project_id, principal)
            _ = require_session(resources, session_id)
            await resources.writer.submit(change)
            self.publish(event, {"session_id": session_id, **fields})
        return {"project_id": self._project_id, "session_id": session_id, **fields}

    def publish(self, kind: str, data: dict[str, object]) -> None:
        body = msgspec.json.encode({"project_id": self._project_id, **data})
        event = self._ring.append(kind, body.decode())
        _ = self._socket.publish_event(event, project_id=self._project_id, session_id=None)


def require_session(resources: ProjectResources, session_id: str) -> WorkSession:
    with resources.reads.connection() as conn:
        session = load_session(conn, resources.project_id, session_id)
    if session is None:
        raise _invalid("Session is not registered in this project")
    return session


def _remove_folder(folder: Path) -> None:
    """The session is already gone, so a folder that stays behind is only logged."""
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        return
    except OSError as error:
        _LOG.warning("session folder %s was not fully removed: %s", folder, error)
