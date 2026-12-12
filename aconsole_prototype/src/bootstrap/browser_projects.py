"""Select, switch and hide the projects offered by the browser shell."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.settings_lease import SettingsLease
from contracts import browser_command_dto as dto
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

type BuildWorkspace = Callable[[str], BrowserWorkspace]
type StopSessions = Callable[[str], Awaitable[None]]

_LOG = logging.getLogger(__name__)


@final
class BrowserProjects:
    def __init__(
        self, config: AppConfig, settings: SettingsLease, access: BrowserAccess,
        build: BuildWorkspace, stop_sessions: StopSessions,
    ) -> None:
        self._config = config
        self._settings = settings
        self._access = access
        self._build = build
        self._stop_sessions = stop_sessions
        self._pending = asyncio.Lock()
        self.workspace: BrowserWorkspace | None = None

    def select_initial(self) -> None:
        """Choose the configured project, or else the one saved by the last switch."""
        root = self._config.project_root or selected_root(self._settings.connection)
        if root is None:
            return
        try:
            root = _path(str(root), directory=True)
        except AconsoleError:
            if self._config.project_root is not None:
                raise
            return
        with self._settings.connection as settings:
            project_id = register_root(settings, root, self._config.settings_path)
            self._publish(self._build(project_id), root)

    def _publish(self, workspace: BrowserWorkspace, root: Path) -> None:
        self.workspace = workspace
        self._access.project_id = workspace.project_id
        self._access.project_root = str(root)

    def authorize(self, principal: Principal) -> None:
        if principal.project_id != self._access.project_id:
            raise AconsoleError(
                ErrorCode.INGEST_UNAUTHORIZED, ErrorCategory.SECURITY,
                "Project selection changed. Reload this page.",
            )

    def list(self, principal: Principal, _raw: object) -> list[dict[str, object]]:
        self.authorize(principal)
        return [
            {"project_id": project, "name": name, "root": root, "last_opened_ms": opened,
             "current": project == self._access.project_id, "exists": Path(root).is_dir()}
            for project, name, root, opened in list_projects(self._settings.connection)
        ]

    def forget(self, principal: Principal, raw: object) -> dict[str, object]:
        """Hide a project from the switcher; its state database stays on disk."""
        self.authorize(principal)
        if not isinstance(raw, dto.ForgetProjectParams):
            raise _invalid("Invalid project.")
        if raw.root == self._access.project_root:
            raise _invalid("Switch to another project before removing this one from the list.")
        with self._settings.connection as settings:
            hide_project(settings, raw.root)
        return {"root": raw.root, "forgotten": True}

    async def open(self, principal: Principal, raw: object) -> dict[str, str]:
        """Switch projects; the current one keeps running until the new one is open."""
        if not isinstance(raw, dto.OpenWorkspaceParams):
            raise _invalid("Invalid project folder.")
        root = _path(raw.root, directory=True)
        async with self._pending:
            self.authorize(principal)
            previous = self.workspace
            if previous is not None and self._access.project_root == str(root):
                return {"project_id": previous.project_id}
            with self._settings.connection as settings:
                project_id = register_root(settings, root, self._config.settings_path)
                workspace = self._build(project_id)
                try:
                    _ = await workspace.projects.activate(project_id, Principal(project_id))
                    save_selection(settings, root)
                    settings.commit()
                except Exception as error:
                    await workspace.projects.deactivate(project_id)
                    raise _invalid(f"Could not open project: {error}") from error
            self._publish(workspace, root)
            if previous is not None:
                await self._release(previous)
            return {"project_id": project_id}

    async def _release(self, previous: BrowserWorkspace) -> None:
        """The switch has already happened, so a failed cleanup must not report it as failed."""
        try:
            await self._stop_sessions(previous.project_id)
        except Exception:
            _LOG.exception("could not stop the agents of project %s", previous.project_id)
        try:
            await previous.close_before(asyncio.get_running_loop().time() + 5.0)
        except Exception:
            _LOG.exception("could not close project %s", previous.project_id)

    def register_profile(self, principal: Principal, raw: object) -> dict[str, str]:
        self.authorize(principal)
        if not isinstance(raw, dto.RegisterProfileParams) or self.workspace is None:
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
