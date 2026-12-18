from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from time import time
from types import SimpleNamespace

from bootstrap import browser_terminal_status as status
from contracts.cli_limits_dto import CliQuotaWindow
from infrastructure.agents import claude_quota_statusline as statusline
from infrastructure.agents.claude_account_limits import claude_token, parse_claude_usage
from infrastructure.agents.opencode_account_limits import parse_opencode_limits
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_REPLY = """{"location":{"directory":"/p"},"data":{"workspace":{"id":"w","usageURL":"u"},
"go":{"rolling":{"percent":0,"limited":false,"resetsAt":1796944566724},
"weekly":{"percent":7,"limited":false,"resetsAt":1797206400000},
"monthly":{"percent":13,"limited":true,"resetsAt":1798491412000}},"budgets":[]}}"""


def test_opencode_go_meters_become_windows() -> None:
    windows = parse_opencode_limits("noise\n" + _REPLY)
    assert windows == (
        CliQuotaWindow("5h", 0.0, 1796944566),
        CliQuotaWindow("7d", 7.0, 1797206400),
        CliQuotaWindow("30d", 100.0, 1798491412),
    )


def test_opencode_without_console_sign_in_has_no_windows() -> None:
    assert parse_opencode_limits('{"location":{},"data":null}') == ()
    assert parse_opencode_limits("not json") == ()


def test_account_windows_survive_refresh_and_failed_probe() -> None:
    window = CliQuotaWindow("5h", 40.0, int(time()) + 3600)
    replies: list[tuple[CliQuotaWindow, ...]] = [(window,), ()]
    gate = asyncio.Event()

    async def fetch(_launch: LocalPtyLaunch) -> tuple[CliQuotaWindow, ...]:
        _ = await gate.wait()
        return replies.pop(0)

    async def scenario() -> None:
        limits = status.BrowserTerminalLimits()
        launch = LocalPtyLaunch(Path("/tmp"), Path("/usr/bin/codex"))
        read = limits._account(("profile", launch.executable), launch, fetch)  # pyright: ignore[reportPrivateUsage]
        assert not read.task.done()
        gate.set()
        await read.task
        read = limits._account(("profile", launch.executable), launch, fetch)  # pyright: ignore[reportPrivateUsage]
        assert read.windows == (window,)
        read.started_at -= status._REFRESH_S  # pyright: ignore[reportPrivateUsage]
        read = limits._account(("profile", launch.executable), launch, fetch)  # pyright: ignore[reportPrivateUsage]
        assert read.windows == (window,), "refresh in flight must keep the last windows"
        await read.task
        read = limits._account(("profile", launch.executable), launch, fetch)  # pyright: ignore[reportPrivateUsage]
        assert read.windows == (window,), "an empty probe must not erase the last windows"
        await limits.close()

    asyncio.run(scenario())


def test_claude_usage_reply_becomes_windows() -> None:
    reply = ('{"five_hour":{"utilization":12.0,"resets_at":"2026-12-18T15:00:00.123+00:00"},'
             '"seven_day":{"utilization":40,"resets_at":"2026-12-22T10:00:00Z"},'
             '"seven_day_opus":null,'
             '"extra_usage":{"is_enabled":false,"utilization":3}}')
    assert parse_claude_usage(reply) == (
        CliQuotaWindow("5h", 12.0, 1797606000),
        CliQuotaWindow("7d", 40.0, 1797933600),
    )
    assert parse_claude_usage("<html>") == ()


def test_claude_token_skips_expired_login() -> None:
    later = int((time() + 3600) * 1000)
    raw = f'{{"claudeAiOauth":{{"accessToken":"t","expiresAt":{later}}}}}'.encode()
    assert claude_token(raw) == "t"
    assert claude_token(raw.replace(str(later).encode(), b"1000")) is None
    assert claude_token(b"{}") is None


def test_claude_statusline_keeps_last_windows(tmp_path: Path) -> None:
    script = Path(statusline.__file__)
    target = tmp_path / "limits.json"
    first = '{"rate_limits":{"five_hour":{"used_percentage":30,"resets_at":2000000000}}}'
    for payload in (first, "{}"):
        _ = subprocess.run([sys.executable, "-I", str(script), str(target)], input=payload,
                           text=True, check=True, capture_output=True)
    assert '"used_percent": 30' in target.read_text()


def test_claude_shows_last_snapshot_before_first_reply() -> None:
    window = CliQuotaWindow("5h", 55.0, int(time()) + 3600)

    async def scenario() -> None:
        limits = status.BrowserTerminalLimits()
        limits._stored["claude"] = ((window,), 1_000)  # pyright: ignore[reportPrivateUsage]
        capture = SimpleNamespace(read_observation=lambda: (0, ()))
        terminal = SimpleNamespace(profile="claude", project_id="p", launch=None,
                                   claude=capture, running=True, busy=False)
        rows = limits.list("p", [(("p", "s"), terminal)])  # pyright: ignore[reportArgumentType]
        assert rows[0].status == "ready" and rows[0].windows == (window,)
        await limits.close()

    asyncio.run(scenario())
