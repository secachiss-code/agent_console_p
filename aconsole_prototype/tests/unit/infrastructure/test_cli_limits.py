from __future__ import annotations

import asyncio
from pathlib import Path
from time import time

from bootstrap import browser_terminal_status as status
from contracts.cli_limits_dto import CliQuotaWindow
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
