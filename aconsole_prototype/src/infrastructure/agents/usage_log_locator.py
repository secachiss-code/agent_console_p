"""Find the provider log of one known provider session.

Paths a CLI reports are in its own view of the filesystem. A CLI started on
the host through ``host-spawn`` sees ``/home/...``; the daemon may run in a
container that sees the same files under ``/run/host``. The log is never
guessed from the working directory: parallel launches share it.
"""

from __future__ import annotations

import getpass
import glob
import os
from pathlib import Path

from infrastructure.agents.usage_log_dto import UsageLogKind, UsageSource
from infrastructure.agents.usage_source_error import UsageSourceError

_HOST_ROOT = Path("/run/host")
_CONTAINERS = (".containers", "containers")


def daemon_path(path: str, *, on_host: bool) -> Path:
    """Map a path reported by a CLI into the daemon's view."""
    found = Path(path)
    if on_host and found.is_absolute() and not found.is_relative_to(_HOST_ROOT):
        return _HOST_ROOT / found.relative_to("/")
    return found


def log_path(source: UsageSource) -> Path:
    """The log of ``source``; a Codex rollout without a path is found by its exact id."""
    if source.path:
        known = Path(source.path)
        for path in (known, _other_view(known)):
            if path.is_file():
                return path
    if source.kind is UsageLogKind.CODEX_ROLLOUT:
        name = f"rollout-*-{glob.escape(source.provider_session_id)}.jsonl"
        home = codex_home(Path(source.executable or "codex"))
        found = next(iter(sorted((home / "sessions").glob(f"*/*/*/{name}"))), None)
        if found is not None:
            return found
    if source.path:
        return Path(source.path)
    raise UsageSourceError(
        f"No log of session {source.provider_session_id} was found", missing=True)


def claude_subagents(parent: UsageSource) -> tuple[UsageSource, ...]:
    """Transcripts of the subagents of one Claude session; Claude keeps them beside its own."""
    if parent.kind is not UsageLogKind.CLAUDE_TRANSCRIPT or not parent.path:
        return ()
    folder = log_path(parent).with_suffix("") / "subagents"
    return tuple(
        UsageSource(kind=parent.kind, session_id=parent.session_id, path=str(file),
                    provider_session_id=f"{parent.provider_session_id}/{file.stem}",
                    executable=parent.executable)
        for file in sorted(folder.glob("**/*.jsonl")))


def codex_home(executable: Path) -> Path:
    on_host = executable.is_relative_to(_HOST_ROOT)
    configured = os.environ.get("CODEX_HOME")
    if configured:
        return daemon_path(configured, on_host=on_host)
    parts = executable.parts
    for index in range(len(parts) - 2):
        if parts[index:index + 2] == _CONTAINERS:
            return Path(*parts[:index + 3]) / ".codex"
    if on_host:
        return _HOST_ROOT / "home" / getpass.getuser() / ".codex"
    return Path.home() / ".codex"


def _other_view(path: Path) -> Path:
    """The same file for a daemon that moved between the host and a container."""
    if path.is_relative_to(_HOST_ROOT):
        return Path("/") / path.relative_to(_HOST_ROOT)
    return _HOST_ROOT / path.relative_to("/") if path.is_absolute() else path
