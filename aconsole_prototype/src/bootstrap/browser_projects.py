"""Select, switch and hide the projects offered by the browser shell."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.project_releases import ProjectReleases, StopSessions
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
from infrastructure.persistence.local_workspace import (
    list_profiles,
    project_id_for,
    register_root,
)

type BuildWorkspace = Callable[[str, Path], BrowserWorkspace]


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
        self._releases = ProjectReleases(stop_sessions)
        self._closed = False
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
            self._publish(self._build(project_id, root), root)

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
            project_id = project_id_for(self._settings.connection, root)
            await self._releases.wait(project_id)
            workspace = self._build(project_id, root)
            try:
                _ = await workspace.projects.activate(project_id, Principal(project_id))
                self._register(root)
            except BaseException as error:
                discarded = self._releases.start(workspace, stop_agents=False)
                if not isinstance(error, Exception):
                    raise
                await asyncio.shield(discarded)
                raise _invalid(f"Could not open project: {error}") from error
            # No await since the commit: the saved choice and the open project agree.
            self._publish(workspace, root)
            if previous is not None:
                await asyncio.shield(self._releases.start(previous, stop_agents=True))
            return {"project_id": project_id}

    def _register(self, root: Path) -> None:
        """Save the project and its selection together.

        Everyone shares this settings connection, so the transaction must not
        stay open across an await: another command would commit it halfway.
        """
        if self._closed:
            raise _invalid("AConsole is shutting down.")
        with self._settings.connection as settings:
            _ = register_root(settings, root, self._config.settings_path)
            save_selection(settings, root)

    async def close_before(self, deadline: float) -> None:
        """Finish a running switch and earlier releases, then close the open project."""
        self._closed = True
        try:
            with suppress(TimeoutError):
                async with asyncio.timeout_at(deadline), self._pending:
                    pass
        finally:
            try:
                await self._releases.close_before(deadline)
            finally:
                if self.workspace is not None:
                    await self.workspace.close_before(deadline)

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
