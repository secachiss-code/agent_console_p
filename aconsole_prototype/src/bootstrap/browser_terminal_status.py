"""Project-scoped list of running terminal processes and their usage windows.

Account-wide limits (Codex, OpenCode) are read by a short-lived probe once a
minute. The last good windows stay visible while a new probe runs or after it
fails, so the sidebar never blanks between refreshes; only an expired window
(``resets_at`` in the past) is dropped.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass
from pathlib import Path
from time import time

import msgspec

from bootstrap.browser_terminal_entry import BrowserTerminal, TerminalKey
from contracts.cli_limits_dto import CliLimitStatus, CliQuotaWindow, RunningCliLimits
from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.agents.codex_account_limits import fetch_codex_limits
from infrastructure.agents.opencode_account_limits import fetch_opencode_limits
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_REFRESH_S = 60.0

type _Fetch = Callable[[LocalPtyLaunch], Coroutine[None, None, tuple[CliQuotaWindow, ...]]]


@dataclass(slots=True)
class _AccountRead:
    task: asyncio.Task[tuple[CliQuotaWindow, ...]]
    started_at: float
    windows: tuple[CliQuotaWindow, ...] = ()
    updated_at: int | None = None
    harvested: bool = False

    def harvest(self) -> None:
        if self.harvested or not self.task.done():
            return
        self.harvested = True
        if self.task.cancelled() or self.task.exception() is not None:
            return
        fresh = self.task.result()
        if fresh:
            self.windows, self.updated_at = fresh, int(time())


def _account_fetch(launch: LocalPtyLaunch | None) -> _Fetch | None:
    if launch is None:
        return None
    stem = launch.executable.stem.lower()
    if stem == "codex":
        return fetch_codex_limits
    if stem.startswith("opencode"):
        return fetch_opencode_limits
    return None


class BrowserTerminalLimits:
    def __init__(self) -> None:
        self._accounts: dict[Path, _AccountRead] = {}
        self._claude: dict[TerminalKey, tuple[tuple[CliQuotaWindow, ...], int]] = {}

    def list(
        self, project: str, terminals: Iterable[tuple[TerminalKey, BrowserTerminal]],
    ) -> tuple[RunningCliLimits, ...]:
        running = [(key[1], terminal) for key, terminal in terminals
                   if key[0] == project and terminal.running]
        return tuple(msgspec.structs.replace(self._entry(session_id, terminal), busy=terminal.busy)
                     for session_id, terminal in running)

    def _entry(self, session_id: str, terminal: BrowserTerminal) -> RunningCliLimits:
        if terminal.claude is not None:
            return self._claude_entry(
                (terminal.project_id, session_id), terminal.profile, terminal.claude)
        launch = terminal.launch
        fetch = _account_fetch(launch)
        if launch is None or fetch is None:
            unsupported = CliLimitStatus.UNSUPPORTED
            return RunningCliLimits(session_id, terminal.profile, unsupported, (), None)
        read = self._account(launch, fetch)
        windows = _fresh(read.windows)
        if windows:
            status = CliLimitStatus.READY
        elif not read.task.done():
            status = CliLimitStatus.WAITING
        else:
            status = CliLimitStatus.UNAVAILABLE
        return RunningCliLimits(session_id, terminal.profile, status, windows, read.updated_at)

    def _claude_entry(
        self, key: TerminalKey, profile: str, capture: ClaudeQuotaCapture,
    ) -> RunningCliLimits:
        current = capture.read()
        if current:
            self._claude[key] = (current, int(time()))
        windows, updated_at = self._claude.get(key, ((), None))
        windows = _fresh(windows)
        status = CliLimitStatus.READY if windows else CliLimitStatus.WAITING
        return RunningCliLimits(key[1], profile, status, windows, updated_at)

    def _account(self, launch: LocalPtyLaunch, fetch: _Fetch) -> _AccountRead:
        read = self._accounts.get(launch.executable)
        if read is not None:
            read.harvest()
        now = asyncio.get_running_loop().time()
        if read is None or (read.task.done() and now - read.started_at >= _REFRESH_S):
            task = asyncio.create_task(fetch(launch))
            if read is None:
                read = _AccountRead(task, now)
                self._accounts[launch.executable] = read
            else:
                read.task, read.started_at, read.harvested = task, now, False
        return read

    async def close(self) -> None:
        tasks = tuple(read.task for read in self._accounts.values())
        for task in tasks:
            if not task.done():
                _ = task.cancel()
        _ = await asyncio.gather(*tasks, return_exceptions=True)
        self._accounts.clear()
        self._claude.clear()


def _fresh(windows: tuple[CliQuotaWindow, ...]) -> tuple[CliQuotaWindow, ...]:
    now = time()
    return tuple(window for window in windows if window.resets_at is None or window.resets_at > now)
