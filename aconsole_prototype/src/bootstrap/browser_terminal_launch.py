"""Start one CLI in a PTY with its approvals, usage tracking and project access."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import final
from uuid import UUID

from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_terminal_approvals import abandon, follow_exit, prepare_launch
from bootstrap.browser_terminal_entry import BrowserTerminal, TerminalKey
from bootstrap.browser_terminal_profile import SessionHome, launch_profile
from bootstrap.project_access import ProjectAccess, open_access
from bootstrap.settings_lease import SettingsLease
from bootstrap.terminal_exits import TerminalExits
from bootstrap.usage_tracker import UsageTracker
from contracts import command_dto as dto
from core.errors.aconsole_error import AconsoleError
from infrastructure.agents.approval_hook_launch import agent_kind
from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture, prepare_claude_capture
from infrastructure.agents.dialog_files import dialog_path, read_dialog
from infrastructure.agents.dialog_launch import DialogLaunch
from infrastructure.agents.dialog_values import text
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_services import ExecutionServices

type Output = Callable[[str, UUID, bytes], None]


def manager_key(key: TerminalKey) -> str:
    """Projects may hold sessions with the same id, for example after a copied database."""
    return "/".join(key)


@final
class TerminalLauncher:
    def __init__(
        self, settings: SettingsLease, execution: ExecutionServices | None,
        approvals: BrowserApprovals | None, manager: PtyManager, exits: TerminalExits,
        sessions: dict[TerminalKey, BrowserTerminal], output: Output,
    ) -> None:
        self._settings = settings
        self._execution = execution
        self._approvals = approvals
        self._manager = manager
        self._exits = exits
        self._sessions = sessions
        self._output = output

    async def launch(
        self, project: str, home: SessionHome, raw: dto.PtyCreateParams, cols: int, rows: int,
    ) -> BrowserTerminal:
        profile, executable = await launch_profile(
            self._settings, home, raw, local=self._execution is None)
        await home.begin()
        launch = LocalPtyLaunch(home.root, executable) if self._execution is None else None
        capture = prepare_claude_capture(launch)
        usage = UsageTracker(home.usage, raw.session_id, launch, capture,
                             profile=profile, settings=self._settings)
        web = home.web(self._approvals) if home.web is not None else None
        access = await open_access(home.state, raw.session_id, launch, profile, executable, web,
                                   home.economy)
        economy = home.economy
        if economy is not None:
            economy.profile = profile
        caching = (await economy.launch(profile, executable)
                   if economy is not None and launch is not None else None)
        # Only a local launch registers its values; another one gets a token of its own.
        token = economy.token if economy is not None and launch is not None else object()
        try:
            return await self._start(project, home, raw, cols, rows, profile, executable, launch,
                                     capture, usage, access, caching, token)
        except BaseException:
            # Any failure before the agent runs forgets this launch, and only this one.
            if economy is not None:
                economy.ended(token)
            raise

    async def _start(
        self, project: str, home: SessionHome, raw: dto.PtyCreateParams, cols: int, rows: int,
        profile: str, executable: Path, launch: LocalPtyLaunch | None,
        capture: ClaudeQuotaCapture | None, usage: UsageTracker, access: ProjectAccess | None,
        caching: tuple[dict[str, object], dict[str, object]] | None, token: object,
    ) -> BrowserTerminal:
        key, name = (project, raw.session_id), manager_key((project, raw.session_id))
        terminal_id: UUID | None = None
        kind = agent_kind(executable, profile)
        history = (dialog_path(self._settings.path, project, raw.session_id, profile)
                   if raw.unified and launch is not None and kind is not None
                   and self._settings.path is not None else None)
        resume = text(read_dialog(history).get("provider_id"))
        launch, agent = await prepare_launch(
            self._approvals, launch, capture, project, raw.session_id, profile, usage, access,
            caching, resume_session=resume if history is not None and kind == "opencode" else "")
        if access is not None:
            access.agent = agent

        def emit(chunk: bytes) -> None:
            if terminal_id is not None:
                current = self._sessions.get(key)
                if current is not None and current.pty_id == terminal_id:
                    current.mark_output()
                self._output(project, terminal_id, chunk)

        def build(_sink: Callable[[bytes], None]) -> PtySession:
            if self._execution is not None:
                return self._execution.agent(
                    home.root, (str(executable),), emit,
                    access=access.folder if access else None,
                    deadline=asyncio.get_running_loop().time() + 20.0)
            if launch is None:
                raise RuntimeError("Local CLI execution is unavailable")
            if history is not None and kind is not None:
                return PtySession(DialogLaunch(launch.cwd, launch.executable, launch.args,
                                               launch.extra_env, kind, history), emit)
            return PtySession(launch, emit)

        try:
            handle = await self._manager.start(name, build)
            terminal_id = handle.pty_id
            session = self._manager.get_session(name, handle.pty_id)
            session.resize(cols, rows)
        except (OSError, RuntimeError, LookupError, ValueError, AconsoleError) as error:
            abandon(self._approvals, agent, capture, access)
            _ = await self._manager.stop(name)
            raise _invalid(f"Could not start {profile}: {error}") from error
        terminal = self._sessions[key] = BrowserTerminal(
            project, profile, handle.pty_id, session, launch, capture,
            access.kind if access else "none", dialog=history)
        exit_task = follow_exit(self._approvals, agent, session, capture, usage, access,
                                unified=history is not None)
        economy = home.economy
        if economy is not None:
            exit_task.add_done_callback(lambda _: economy.ended(token))
        self._exits.add(exit_task, key)
        return terminal
