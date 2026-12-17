"""Browser commands about projects. The control connection sends them, projects do not."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_access import LOCAL, BrowserAccess
from bootstrap.browser_errors import SHUTTING_DOWN, busy, foreign, invalid
from bootstrap.browser_paths import existing_path, folder
from bootstrap.browser_projects import BrowserProjects
from bootstrap.project_entry_dto import ProjectEntry, ProjectPhase
from bootstrap.settings_lease import SettingsLease
from contracts import browser_command_dto as dto
from infrastructure.persistence.browser_setup_store import (
    hide_project,
    insert_profile,
    list_projects,
)
from infrastructure.persistence.local_workspace import list_profiles, project_id_for
from presentation.transport.rpc_router import RpcRouter

_CLOSE_WAIT_S = 10.0


@final
class ProjectRpc:
    def __init__(
        self, projects: BrowserProjects, settings: SettingsLease, access: BrowserAccess,
    ) -> None:
        self._projects = projects
        self._settings = settings
        self._access = access

    def register(self, router: RpcRouter) -> None:
        router.register("workspace.open", dto.OpenWorkspaceParams, self.open, control=True)
        router.register("project.list", None, self.list, control=True)
        router.register("project.forget", dto.ForgetProjectParams, self.forget, control=True)
        router.register("project.close", dto.ProjectRefParams, self.close, control=True)
        router.register("project.keepOpen", dto.ProjectRefParams, self.keep_open, control=True)
        router.register("project.touch", None, self.touch)
        router.register("profile.register", dto.RegisterProfileParams, self.register_profile)

    async def open(self, principal: Principal, raw: object) -> dict[str, str]:
        _control(principal)
        if not isinstance(raw, dto.OpenWorkspaceParams):
            raise invalid("Invalid project folder.")
        entry = await self._projects.open(folder(raw.root))
        return {"project_id": entry.project_id}

    def list(self, principal: Principal, _raw: object) -> list[dict[str, object]]:
        _control(principal)
        if self._projects.stopping:
            raise busy("AConsole is shutting down.", SHUTTING_DOWN)
        entries = self._projects.entries
        rows = [(project, name, root, opened, entries.get(project))
                for project, name, root, opened in list_projects(self._settings.connection)]
        return [
            {"project_id": project, "name": name, "root": root, "last_opened_ms": opened,
             "current": project == self._access.project_id, "exists": Path(root).is_dir(),
             "state": "closed" if entry is None else entry.phase.value,
             "epoch": None if entry is None else entry.epoch,
             "busy": entry is not None and entry.admits and self._projects.idle.busy(entry),
             "closes_at_ms": None if entry is None else entry.closes_at_ms}
            for project, name, root, opened, entry in rows
        ]

    def forget(self, principal: Principal, raw: object) -> dict[str, object]:
        """Hide a project from the list; its state database stays on disk."""
        _control(principal)
        if not isinstance(raw, dto.ForgetProjectParams):
            raise invalid("Invalid project.")
        if project_id_for(self._settings.connection, Path(raw.root)) in self._projects.entries:
            raise invalid("Close this project before removing it from the list.")
        with self._settings.connection as settings:
            hide_project(settings, raw.root)
        return {"root": raw.root, "forgotten": True}

    async def close(self, principal: Principal, raw: object) -> dict[str, str]:
        """Close the project in the whole daemon. The wait is limited, the closing is not."""
        _control(principal)
        if not isinstance(raw, dto.ProjectRefParams):
            raise invalid("Invalid project.")
        entry = self._named(raw)
        if entry is None:
            return {"project_id": raw.project_id, "state": "closed"}
        if entry.phase is ProjectPhase.OPENING:
            raise busy("This project is still opening.", "opening")
        done, _ = await asyncio.wait({self._projects.begin_close(entry)}, timeout=_CLOSE_WAIT_S)
        return {"project_id": raw.project_id, "state": "closed" if done else "closing"}

    def keep_open(self, principal: Principal, raw: object) -> dict[str, str]:
        _control(principal)
        entry = self._named(raw) if isinstance(raw, dto.ProjectRefParams) else None
        if entry is None or not entry.admits:
            raise invalid("This project is already closed.")
        self._projects.idle.touch(entry)
        return {"project_id": entry.project_id, "state": entry.phase.value}

    def touch(self, principal: Principal, _raw: object) -> dict[str, str]:
        """The admission of this command has already counted as use of the project."""
        return {"state": self._projects.entry(principal).phase.value}

    def register_profile(self, principal: Principal, raw: object) -> dict[str, str]:
        _ = self._projects.entry(principal)
        if not isinstance(raw, dto.RegisterProfileParams):
            raise invalid("Invalid agent profile.")
        name = raw.name.strip()
        if not name or len(name) > 80 or not name.isprintable():
            raise invalid("Enter a profile name between 1 and 80 characters.")
        executable = existing_path(raw.executable)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise invalid("The agent path must be an executable file.")
        with self._settings.connection as settings:
            if not insert_profile(settings, name, executable):
                raise invalid("A profile with this name already exists.")
        self._access.profiles = list_profiles(self._settings.connection)
        return {"profile_id": name}

    def _named(self, ref: dto.ProjectRefParams) -> ProjectEntry | None:
        """The epoch protects a project opened anew from an action of an old tab."""
        entry = self._projects.entries.get(ref.project_id)
        if entry is not None and entry.epoch != ref.epoch:
            raise invalid("This project was opened again since. Refresh the project list.")
        return entry


def _control(principal: Principal) -> None:
    if principal.project_id != LOCAL:
        raise foreign("Projects are managed through the control connection.")
