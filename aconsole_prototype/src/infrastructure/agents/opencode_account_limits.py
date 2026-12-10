"""Read OpenCode Go usage meters through the CLI's own ``api`` subcommand.

``opencode api --standalone GET /api/experimental/usage/limits`` boots a private
server for one request and returns ``{"data": UsageLimits.Info | null}``. The Go
allowance has ``rolling`` (5h), ``weekly`` and ``monthly`` meters with a used
``percent`` and ``resetsAt`` in epoch milliseconds. ``data`` is null when the
CLI is not signed in to an OpenCode Console workspace.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from contracts.cli_limits_dto import CliQuotaWindow
from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.runtime.process_wait import terminate_and_reap

_METERS = (("rolling", "5h"), ("weekly", "7d"), ("monthly", "30d"))


async def fetch_opencode_limits(launch: LocalPtyLaunch) -> tuple[CliQuotaWindow, ...]:
    probe = LocalPtyLaunch(Path.home(), launch.executable)
    args = ("api", "--standalone", "--log-level", "error", "GET", "/api/experimental/usage/limits")
    try:
        async with asyncio.timeout(20):
            child = await asyncio.create_subprocess_exec(
                *probe.command(*args, tty=False), cwd=probe.cwd, env=probe.environment(),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
            )
            try:
                if child.stdout is None:
                    return ()
                raw = await child.stdout.read()
            finally:
                await terminate_and_reap(child)
    except (OSError, TimeoutError, AconsoleError):
        return ()
    return parse_opencode_limits(raw.decode(errors="replace"))


def parse_opencode_limits(text: str) -> tuple[CliQuotaWindow, ...]:
    start = text.find("{")
    if start < 0:
        return ()
    try:
        packet = JsonSerializer.loads(text[start:])
    except (ValueError, AconsoleError):
        return ()
    data = packet.get("data") if isinstance(packet, dict) else None
    go = data.get("go") if isinstance(data, dict) else None
    if not isinstance(go, dict):
        return ()
    return tuple(window for key, label in _METERS
                 if (window := _meter(go.get(key), label)) is not None)


def _meter(raw: JsonValue, label: str) -> CliQuotaWindow | None:
    if not isinstance(raw, dict):
        return None
    percent = raw.get("percent")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return None
    if not 0 <= percent <= 100:
        return None
    if raw.get("limited") is True:
        percent = 100
    reset = raw.get("resetsAt")
    resets_at = None
    if isinstance(reset, (int, float)) and not isinstance(reset, bool):
        resets_at = int(reset // 1000)
    return CliQuotaWindow(label, float(percent), resets_at)
