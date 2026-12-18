"""Collect Claude quota windows using a launch-scoped statusline setting."""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import final

import msgspec

from contracts.cli_limits_dto import CliQuotaWindow
from infrastructure.agents.usage_log_locator import daemon_path
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_SESSION = msgspec.json.Decoder(dict[str, str | None])


@final
class ClaudeQuotaCapture:
    def __init__(self, *, on_host: bool) -> None:
        host_root = Path("/run/host")
        runtime = host_root / "run" / "user" / str(os.getuid()) if on_host else None
        self._directory = TemporaryDirectory(prefix="aconsole-claude-", dir=runtime)
        self._file = Path(self._directory.name) / "limits.json"
        self._on_host = on_host
        target = Path("/") / self._file.relative_to(host_root) if on_host else self._file
        script = Path(__file__).with_name("claude_quota_statusline.py").read_text(encoding="utf-8")
        command = shlex.join(("/usr/bin/python3", "-I", "-c", script, str(target)))
        self.settings: dict[str, object] = {"statusLine": {"type": "command", "command": command}}
        self.args: tuple[str, ...] = ("--settings", msgspec.json.encode(self.settings).decode())

    def read(self) -> tuple[CliQuotaWindow, ...]:
        return self.read_observation()[1]

    def read_observation(self) -> tuple[int, tuple[CliQuotaWindow, ...]]:
        try:
            with self._file.open("rb") as stream:
                at = os.fstat(stream.fileno()).st_mtime_ns // 1_000_000
                return at, msgspec.json.decode(stream.read(4096), type=tuple[CliQuotaWindow, ...])
        except (OSError, msgspec.DecodeError):
            return 0, ()

    def sessions(self) -> tuple[tuple[str, str], ...]:
        """Every session this CLI reported: its id and transcript in the daemon's view."""
        found: list[tuple[str, str]] = []
        for file in sorted(self._file.parent.glob("session-*.json")):
            try:
                raw = _SESSION.decode(file.read_bytes())
            except (OSError, msgspec.DecodeError):
                continue
            ident, path = raw.get("session_id"), raw.get("transcript_path")
            if ident and path:
                found.append((ident, str(daemon_path(path, on_host=self._on_host))))
        return tuple(found)

    def close(self) -> None:
        self._directory.cleanup()


def prepare_claude_capture(launch: LocalPtyLaunch | None) -> ClaudeQuotaCapture | None:
    if launch is None or not (
        launch.executable.stem.lower() == "claude" or "claude-code" in launch.executable.parts
    ):
        return None
    try:
        return ClaudeQuotaCapture(on_host=launch.on_host)
    except OSError:
        return None
