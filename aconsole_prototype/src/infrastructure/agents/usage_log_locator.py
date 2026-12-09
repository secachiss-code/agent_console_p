"""Find the provider log a running CLI writes its token usage to.

Paths a CLI reports are in its own view of the filesystem. A CLI started on
the host through ``host-spawn`` sees ``/home/...``; the daemon may run in a
container that sees the same files under ``/run/host``.
"""

from __future__ import annotations

import getpass
import os
from pathlib import Path

import msgspec

from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_HOST_ROOT = Path("/run/host")
_CONTAINERS = (".containers", "containers")
_STARTUP_SLACK_S = 30.0


def daemon_path(path: str, *, on_host: bool) -> Path:
    """Map a path reported by a CLI into the daemon's view."""
    found = Path(path)
    if on_host and found.is_absolute() and not found.is_relative_to(_HOST_ROOT):
        return _HOST_ROOT / found.relative_to("/")
    return found


def codex_rollout(launch: LocalPtyLaunch, started_at: float, claimed: frozenset[str]) -> str | None:
    """Return the newest unclaimed rollout of ``launch`` started after it."""
    sessions = _codex_home(launch) / "sessions"
    want = _logical(launch.cwd)
    candidates: list[tuple[float, Path]] = []
    for path in sessions.glob("*/*/*/rollout-*.jsonl"):
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        if modified >= started_at - _STARTUP_SLACK_S and str(path) not in claimed:
            candidates.append((modified, path))
    for _, path in sorted(candidates, reverse=True):
        meta = _first_payload(path)
        created = _timestamp(meta.get("timestamp"))
        cwd = meta.get("cwd")
        if (isinstance(cwd, str) and _logical(Path(cwd)) == want
                and (created is None or created >= started_at - _STARTUP_SLACK_S)):
            return str(path)
    return None


def _codex_home(launch: LocalPtyLaunch) -> Path:
    configured = os.environ.get("CODEX_HOME")
    if configured:
        return daemon_path(configured, on_host=launch.on_host)
    parts = launch.executable.parts
    for index in range(len(parts) - 2):
        if parts[index:index + 2] == _CONTAINERS:
            return Path(*parts[:index + 3]) / ".codex"
    if launch.on_host:
        return _HOST_ROOT / "home" / getpass.getuser() / ".codex"
    return Path.home() / ".codex"


def _logical(path: Path) -> str:
    text = str(path)
    if path.is_relative_to(_HOST_ROOT):
        text = "/" + str(path.relative_to(_HOST_ROOT))
    return text.rstrip("/")


def _first_payload(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as stream:
            return msgspec.json.decode(stream.readline(1 << 20), type=_FirstLine).payload
    except (OSError, msgspec.DecodeError):
        return {}


class _FirstLine(msgspec.Struct):
    payload: dict[str, object] = msgspec.field(default_factory=dict[str, object])


def _timestamp(value: object) -> float | None:
    from datetime import datetime

    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None
