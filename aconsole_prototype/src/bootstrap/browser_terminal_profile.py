"""Find the agent profile and executable for one terminal launch."""

from __future__ import annotations

import os
from pathlib import Path

from bootstrap.browser_errors import invalid
from bootstrap.settings_lease import SettingsLease
from contracts.command_dto import PtyCreateParams
from infrastructure.persistence.terminal_profile_store import (
    profile_executable,
    save_profile,
    session_profile,
)
from infrastructure.pty.local_pty_launch import local_path


def launch_profile(
    settings: SettingsLease, project_id: str, request: PtyCreateParams, *, local: bool,
) -> tuple[str, Path]:
    """Use the requested or last used profile, and remember it for the session."""
    connection = settings.connection
    profile = request.profile_id or session_profile(connection, project_id, request.session_id)
    executable = profile_executable(connection, profile) if profile else None
    if executable is not None and local:
        executable = local_path(executable)
    if (profile is None or executable is None or not executable.is_absolute()
            or not executable.is_file() or not os.access(executable, os.X_OK)):
        raise invalid("Choose a registered agent with an available executable.")
    with connection:
        save_profile(connection, project_id, request.session_id, profile)
    return profile, executable
