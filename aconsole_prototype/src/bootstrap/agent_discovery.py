"""Discover available CLI agents without running any executable."""

from __future__ import annotations

import os
import pwd
from pathlib import Path

_AGENT_COMMANDS = {
    "Claude Code": ("claude",),
    "Codex": ("codex",),
    "OpenCode": ("opencode",),
    "Cursor Agent": ("cursor-agent",),
    "Grok": ("grok",),
    "Gemini CLI": ("gemini",),
    "GitHub Copilot": ("copilot",),
    "Aider": ("aider",),
    "Goose": ("goose",),
    "Qwen Code": ("qwen",),
    "Kiro CLI": ("kiro-cli",),
    "OpenHands": ("openhands",),
    "Crush": ("crush",),
}

_USER_BIN_DIRS = (".local/bin", ".npm-global/bin", ".bun/bin", "bin")
_HOST_ROOT = Path("/run/host")


def discover_agents() -> tuple[dict[str, str], ...]:
    """Return one executable per recognized agent in search-path order."""
    directories = _directories()
    found: list[dict[str, str]] = []
    for name, commands in _AGENT_COMMANDS.items():
        executable = next(
            (path for directory in directories for command in commands
             if _executable(path := directory / command)),
            None,
        )
        if executable is not None:
            found.append({"name": name, "executable": str(executable)})
    return tuple(found)


def _directories() -> tuple[Path, ...]:
    directories = [
        Path(entry)
        for key in ("ACONSOLE_AGENT_SEARCH_PATH", "PATH")
        for entry in os.environ.get(key, "").split(os.pathsep)
        if entry and Path(entry).is_absolute()
    ]
    homes = {Path.home()}
    try:
        account = pwd.getpwuid(os.getuid())
        homes.add(Path(account.pw_dir))
        directories.extend(_HOST_ROOT / "home" / account.pw_name / part for part in _USER_BIN_DIRS)
    except KeyError:
        pass
    for home in sorted(homes):
        directories.extend(home / directory for directory in _USER_BIN_DIRS)
        if home.is_absolute():
            directories.extend(
                _HOST_ROOT / home.relative_to("/") / directory for directory in _USER_BIN_DIRS
            )
    directories.extend(_HOST_ROOT / directory for directory in ("usr/local/bin", "usr/bin"))
    return tuple(dict.fromkeys(directories))


def _executable(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False
