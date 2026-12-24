"""One open browser workspace on temporary databases, with fake CLIs."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import final

import msgspec

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_terminal import BrowserTerminals
from bootstrap.browser_terminal_profile import SessionHome
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.extension_services import ExtensionServices
from bootstrap.settings_lease import SettingsLease
from contracts.browser_command_dto import WorkspacePanelParams
from contracts.command_dto import CreateSessionParams, PtyCreateParams
from contracts.snapshot_dto import SessionSnapshot
from infrastructure.persistence.browser_setup_store import insert_profile
from infrastructure.persistence.local_workspace import register_root
from infrastructure.persistence.project_db_registry import ProjectResources
from presentation.transport.ws_gateway import WsGateway


def _password(_service: str, _name: str) -> str:
    return "unit-key"


@final
class WorkspaceRig:
    def __init__(
        self, base: Path, name: str = "project", *, bundled_extensions_dir: Path | None = None,
    ) -> None:
        self.root = base / name
        self.root.mkdir(exist_ok=True)
        path = base / "data" / "settings.db"
        path.parent.mkdir(exist_ok=True)
        config = AppConfig(settings_path=path, read_password=_password,
                           bundled_extensions_dir=bundled_extensions_dir)
        self.settings = SettingsLease.open(path, config.read_password)
        with self.settings.connection as settings:
            self.project = register_root(settings, self.root, path)
        self.extensions = ExtensionServices(config, self.settings)
        self.space = BrowserWorkspace(
            self.project, self.root, config, self.settings, WsGateway(), self.extensions)
        self.who = Principal(self.project, "local")
        self.approvals = BrowserApprovals(self.settings)
        self.approvals.port = lambda: 1
        self.terminals = BrowserTerminals(
            self._home, self.settings, None, local=True, approvals=self.approvals)

    async def __aenter__(self) -> WorkspaceRig:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.terminals.stop_sessions(self.project)
        await self.space.close_before(0.0)
        self.settings.close()

    async def _home(self, who: Principal, session_id: str) -> SessionHome:
        return await self.space.terminal_home(who, session_id, self.root)

    def profile(self, name: str, source: str) -> Path:
        """Register a fake CLI written in Python."""
        folder = self.root.parent / ".containers" / "containers" / f"agent-{name}" / "bin"
        folder.mkdir(parents=True, exist_ok=True)
        executable = folder / name
        _ = executable.write_text(f"#!{sys.executable} -I\n{source}", encoding="utf-8")
        executable.chmod(0o755)
        with self.settings.connection as settings:
            _ = insert_profile(settings, name, executable)
        return executable

    async def session(self, title: str, profile: str) -> str:
        reply = await self.space.create_session(self.who, CreateSessionParams(
            project_id=self.project, request_id=f"req-{title}", title=title, profile_id=profile))
        session = reply["session"]
        assert isinstance(session, SessionSnapshot)
        return session.session_id

    async def start(self, session_id: str) -> None:
        _ = await self.terminals.start(
            self.who, PtyCreateParams(session_id=session_id, cols=80, rows=24))

    async def resources(self) -> ProjectResources:
        return await self.space.projects.activate(self.project, self.who)

    async def panel(self, session_id: str, panel: str, selection: str | None = None, *,
                    scope: str = "project", reindex: bool = False, view: str = "",
                    path: str | None = None, role: str | None = None,
                    mode: str | None = None) -> dict[str, object]:
        return await self.space.read_panel(self.who, WorkspacePanelParams(
            session_id=session_id, panel=panel, selection=selection, scope=scope,
            reindex=reindex, view=view, path=path, role=role, mode=mode))

    async def total(self, session_id: str, scope: str = "session") -> int | None:
        """Input and output tokens shown by the panel; ``None`` when usage is unknown."""
        rows = rows_of(await self.panel(session_id, "tokens", scope))
        return tokens(rows[0]) if rows else None


def rows_of(answer: dict[str, object]) -> list[dict[str, object]]:
    """The panel's data as the browser receives it: one row, several rows or none."""
    data = answer["data"]
    raw = msgspec.json.encode([] if data is None else [data] if isinstance(data, dict) else data)
    return msgspec.json.decode(raw, type=list[dict[str, object]])


def tokens(row: dict[str, object]) -> int:
    return sum(value for key in ("fresh_input_tokens", "cache_read_tokens", "cache_write_tokens",
                                 "output_tokens") if isinstance(value := row[key], int))
