"""Read Claude subscription windows straight from the account, without a reply.

The statusline reports ``rate_limits`` only after Claude answers, and only
while it redraws. This probe asks the same OAuth usage endpoint the CLI's
``/usage`` screen uses, with the token the CLI keeps in
``$CLAUDE_CONFIG_DIR/.credentials.json`` (``~/.claude`` by default). The token
is never refreshed here: refreshing rotates it under the running CLI. An
expired or missing token gives no windows, and the statusline still speaks.
"""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from time import time

from contracts.cli_limits_dto import CliQuotaWindow
from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.runtime.process_wait import terminate_and_reap

_URL = "https://api.anthropic.com/api/oauth/usage"
_WINDOWS = (("five_hour", "5h"), ("seven_day", "7d"),
            ("seven_day_opus", "7d Opus"), ("seven_day_sonnet", "7d Sonnet"))
_READ = 'cat "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/.credentials.json"'


async def fetch_claude_limits(launch: LocalPtyLaunch) -> tuple[CliQuotaWindow, ...]:
    try:
        async with asyncio.timeout(10):
            token = claude_token(await _credentials(launch))
            if token is None:
                return ()
            body = await asyncio.to_thread(_get, token)
    except (OSError, TimeoutError, ValueError, AconsoleError, urllib.error.URLError):
        return ()
    return parse_claude_usage(body)


async def _credentials(launch: LocalPtyLaunch) -> bytes:
    env = dict(launch.extra_env)
    if not launch.on_host:
        root = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        return await asyncio.to_thread((root / ".credentials.json").read_bytes)
    # A host CLI keeps its files in the host home, which only the host shell knows.
    probe = LocalPtyLaunch(Path.home(), Path("/run/host/usr/bin/sh"), extra_env=launch.extra_env)
    child = await asyncio.create_subprocess_exec(
        *probe.command("-c", _READ, tty=False), cwd=probe.cwd, env=probe.environment(),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
    )
    try:
        if child.stdout is None:
            return b""
        return await child.stdout.read(1 << 16)
    finally:
        await terminate_and_reap(child)


def claude_token(raw: bytes) -> str | None:
    """The OAuth access token, unless it is missing or already expired."""
    try:
        packet = JsonSerializer.loads(raw.decode(errors="replace"))
    except (ValueError, AconsoleError):
        return None
    oauth = packet.get("claudeAiOauth") if isinstance(packet, dict) else None
    if not isinstance(oauth, dict):
        return None
    token, expires = oauth.get("accessToken"), oauth.get("expiresAt")
    if not isinstance(token, str) or not token:
        return None
    if isinstance(expires, (int, float)) and not isinstance(expires, bool) \
            and expires / 1000 <= time() + 30:
        return None
    return token


def _get(token: str) -> str:
    request = urllib.request.Request(_URL, headers={
        "Authorization": f"Bearer {token}",
        "anthropic-beta": "oauth-2025-04-20",
        "Accept": "application/json",
        "User-Agent": "aconsole",
    })
    with urllib.request.urlopen(request, timeout=8) as reply:  # noqa: S310  # pyright: ignore[reportAny]
        raw: bytes = reply.read(1 << 16)  # pyright: ignore[reportAny]
    return raw.decode(errors="replace")


def parse_claude_usage(text: str) -> tuple[CliQuotaWindow, ...]:
    try:
        packet = JsonSerializer.loads(text)
    except (ValueError, AconsoleError):
        return ()
    if not isinstance(packet, dict):
        return ()
    windows = [window for key, label in _WINDOWS
               if (window := _window(packet.get(key), label)) is not None]
    extra = packet.get("extra_usage")
    if isinstance(extra, dict) and extra.get("is_enabled") is True:
        spend = _window(extra, "Spend")
        if spend is not None:
            windows.append(spend)
    return tuple(windows)


def _window(raw: JsonValue, label: str) -> CliQuotaWindow | None:
    if not isinstance(raw, dict):
        return None
    used = raw.get("utilization")
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
        return None
    return CliQuotaWindow(label, float(used), _epoch(raw.get("resets_at")))


def _epoch(raw: JsonValue) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return int(raw // 1000 if raw > 1e11 else raw)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return int(datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None
