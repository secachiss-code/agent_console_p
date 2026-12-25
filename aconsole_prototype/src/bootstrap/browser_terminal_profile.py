"""Find the agent profile and executable for one terminal launch."""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from application.use_cases.read_project_state import ReadProjectState
from bootstrap.agent_web import AgentWeb
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid
from bootstrap.context_economy import ContextEconomy
from bootstrap.settings_lease import SettingsLease
from bootstrap.usage_collector import UsageCollector
from contracts.command_dto import PtyCreateParams
from contracts.web_session import WEB_PROFILE
from infrastructure.persistence.terminal_profile_store import profile_executable
from infrastructure.pty.local_pty_launch import local_path


@dataclass(frozen=True, slots=True)
class SessionHome:
    """Where the agent of one session runs, and the profile it used last."""

    root: Path
    profile: str | None
    remember: Callable[[str], Awaitable[None]]
    usage: UsageCollector
    begin: Callable[[], Awaitable[None]]
    """Save the state the session starts from; only its first start counts."""
    state: ReadProjectState
    web: Callable[[BrowserApprovals | None], AgentWeb] | None = None
    """Conversations with web models for the agent of this session."""
    economy: ContextEconomy | None = None
    """«Экономия контекста» of the project, with the ledger of delivered answers."""


async def launch_profile(
    settings: SettingsLease, home: SessionHome, request: PtyCreateParams, *, local: bool,
) -> tuple[str, Path]:
    """Use the requested or last used profile, and remember it for the session."""
    if home.profile == WEB_PROFILE:
        raise invalid("This session belongs to Web: start the agent in a session of its own.")
    connection = settings.connection
    profile = request.profile_id or home.profile
    executable = profile_executable(connection, profile) if profile else None
    if executable is not None and local:
        executable = local_path(executable)
    if (profile is None or executable is None or not executable.is_absolute()
            or not executable.is_file() or not os.access(executable, os.X_OK)):
        raise invalid("Choose a registered agent with an available executable.")
    if profile != home.profile:
        await home.remember(profile)
    return profile, executable
