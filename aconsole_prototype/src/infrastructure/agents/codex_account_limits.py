"""Read Codex account limits through its documented stdio App Server."""

from __future__ import annotations

import asyncio
from pathlib import Path

import msgspec

from contracts.cli_limits_dto import CliQuotaWindow
from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.runtime.process_wait import terminate_and_reap


async def fetch_codex_limits(launch: LocalPtyLaunch) -> tuple[CliQuotaWindow, ...]:
    probe = LocalPtyLaunch(Path.home(), launch.executable)
    try:
        async with asyncio.timeout(8):
            child = await asyncio.create_subprocess_exec(
                *probe.command("app-server", tty=False), cwd=probe.cwd, env=probe.environment(),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
            )
            try:
                if child.stdin is None or child.stdout is None:
                    return ()
                _send(child.stdin, {"id": 1, "method": "initialize", "params": {
                    "clientInfo": {"name": "aconsole", "title": "AConsole", "version": "0.2.38"},
                }})
                if not await _response(child.stdout, 1):
                    return ()
                _send(child.stdin, {"method": "initialized"})
                _send(child.stdin, {"id": 2, "method": "account/rateLimits/read"})
                result = await _response(child.stdout, 2)
                return _windows(result.get("rateLimits"))
            finally:
                await terminate_and_reap(child)
    except (OSError, TimeoutError, ValueError, AconsoleError):
        return ()


def _send(stdin: asyncio.StreamWriter, message: dict[str, JsonValue]) -> None:
    stdin.write(msgspec.json.encode(message) + b"\n")


async def _response(stdout: asyncio.StreamReader, request_id: int) -> dict[str, JsonValue]:
    while line := await stdout.readline():
        packet = JsonSerializer.loads(line.decode())
        if isinstance(packet, dict) and packet.get("id") == request_id:
            result = packet.get("result")
            return result if isinstance(result, dict) else {}
    return {}


def _windows(limits: JsonValue) -> tuple[CliQuotaWindow, ...]:
    if not isinstance(limits, dict):
        return ()
    windows: list[CliQuotaWindow] = []
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        percent = window.get("usedPercent")
        if isinstance(percent, bool) or not isinstance(percent, (int, float)):
            continue
        if not 0 <= percent <= 100:
            continue
        minutes = window.get("windowDurationMins")
        label = _window_label(minutes, key)
        reset = window.get("resetsAt")
        windows.append(CliQuotaWindow(label, float(percent), reset if type(reset) is int else None))
    return tuple(windows)


def _window_label(minutes: JsonValue, fallback: str) -> str:
    if type(minutes) is not int or minutes <= 0:
        return fallback.capitalize()
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"
