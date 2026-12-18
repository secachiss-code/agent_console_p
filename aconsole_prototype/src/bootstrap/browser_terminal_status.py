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
from time import time, time_ns

import msgspec

from bootstrap.browser_terminal_entry import BrowserTerminal, TerminalKey
from bootstrap.settings_lease import SettingsLease
from contracts.cli_limits_dto import CliLimitStatus, CliQuotaWindow, RunningCliLimits
from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.agents.codex_account_limits import fetch_codex_limits
from infrastructure.agents.opencode_account_limits import fetch_opencode_limits
from infrastructure.persistence.quota_snapshot_store import save_windows
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_REFRESH_S = 60.0

type _Fetch = Callable[[LocalPtyLaunch], Coroutine[None, None, tuple[CliQuotaWindow, ...]]]


@dataclass(slots=True)
class _AccountRead:
    task: asyncio.Task[tuple[tuple[CliQuotaWindow, ...], int]]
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
        fresh, observed_ms = self.task.result()
        if fresh:
            self.windows, self.updated_at = fresh, observed_ms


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
    def __init__(self, settings: SettingsLease | None = None) -> None:
        self._settings: SettingsLease | None = settings
        self._accounts: dict[tuple[str, Path], _AccountRead] = {}
        self._saved: dict[tuple[str, Path], int] = {}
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
        key = (terminal.profile, launch.executable)
        read = self._account(key, launch, fetch)
        if (self._settings is not None and read.updated_at is not None
                and self._saved.get(key) != read.updated_at):
            save_windows(self._settings.connection, terminal.profile, "account_probe",
                         read.windows, read.updated_at)
            self._saved[key] = read.updated_at
        windows = _fresh(read.windows)
        if windows:
            status = CliLimitStatus.READY
        elif not read.task.done():
            status = CliLimitStatus.WAITING
        else:
            status = CliLimitStatus.UNAVAILABLE
        return RunningCliLimits(session_id, terminal.profile, status, windows,
                                None if read.updated_at is None else read.updated_at // 1000)

    def _claude_entry(
        self, key: TerminalKey, profile: str, capture: ClaudeQuotaCapture,
    ) -> RunningCliLimits:
        at, current = capture.read_observation()
        if current:
            self._claude[key] = (current, at // 1000)
        windows, updated_at = self._claude.get(key, ((), None))
        windows = _fresh(windows)
        status = CliLimitStatus.READY if windows else CliLimitStatus.WAITING
        return RunningCliLimits(key[1], profile, status, windows, updated_at)

    def _account(
        self, key: tuple[str, Path], launch: LocalPtyLaunch, fetch: _Fetch,
    ) -> _AccountRead:
        read = self._accounts.get(key)
        if read is not None:
            read.harvest()
        now = asyncio.get_running_loop().time()
        if read is None or (read.task.done() and now - read.started_at >= _REFRESH_S):
            task = asyncio.create_task(_fetch_observation(launch, fetch))
            if read is None:
                read = _AccountRead(task, now)
                self._accounts[key] = read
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
        self._saved.clear()
        self._claude.clear()


async def _fetch_observation(
    launch: LocalPtyLaunch, fetch: _Fetch,
) -> tuple[tuple[CliQuotaWindow, ...], int]:
    return await fetch(launch), time_ns() // 1_000_000


def _fresh(windows: tuple[CliQuotaWindow, ...]) -> tuple[CliQuotaWindow, ...]:
    now = time()
    return tuple(window for window in windows if window.resets_at is None or window.resets_at > now)
