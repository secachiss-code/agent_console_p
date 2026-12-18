"""Project-scoped list of running terminal processes and their usage windows.

Account-wide limits (Claude, Codex, OpenCode) are read by a short-lived probe
once a minute; Claude also reports them through its statusline. The last good
windows stay visible while a new probe runs, after it fails and after a daemon
restart (from ``quota_snapshots``); only an expired window is dropped.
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
from infrastructure.agents.claude_account_limits import fetch_claude_limits
from infrastructure.agents.codex_account_limits import fetch_codex_limits
from infrastructure.agents.opencode_account_limits import fetch_opencode_limits
from infrastructure.persistence.quota_snapshot_store import load_windows, save_windows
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


def _account_fetch(launch: LocalPtyLaunch | None, *, claude: bool) -> _Fetch | None:
    if launch is None:
        return None
    if claude:
        return fetch_claude_limits
    stem = launch.executable.stem.lower()
    if stem == "codex":
        return fetch_codex_limits
    if stem.startswith("opencode"):
        return fetch_opencode_limits
    return None


type _Seen = tuple[tuple[CliQuotaWindow, ...], int]


class BrowserTerminalLimits:
    def __init__(self, settings: SettingsLease | None = None) -> None:
        self._settings: SettingsLease | None = settings
        self._accounts: dict[tuple[str, Path], _AccountRead] = {}
        self._saved: dict[tuple[str, str], int] = {}
        self._claude: dict[TerminalKey, _Seen] = {}
        self._stored: dict[str, _Seen | None] = {}

    def list(
        self, project: str, terminals: Iterable[tuple[TerminalKey, BrowserTerminal]],
    ) -> tuple[RunningCliLimits, ...]:
        running = [(key[1], terminal) for key, terminal in terminals
                   if key[0] == project and terminal.running]
        return tuple(msgspec.structs.replace(self._entry(session_id, terminal), busy=terminal.busy)
                     for session_id, terminal in running)

    def _entry(self, session_id: str, terminal: BrowserTerminal) -> RunningCliLimits:
        """The newest open windows among the statusline, the account probe and the last snapshot.

        Every source may be silent for a while: Claude draws its statusline only
        after a reply, a probe may fail or still run. The last confirmed windows
        stay on screen with their age instead of a "waiting" note.
        """
        profile, launch = terminal.profile, terminal.launch
        fetch = _account_fetch(launch, claude=terminal.claude is not None)
        if terminal.claude is None and (launch is None or fetch is None):
            unsupported = CliLimitStatus.UNSUPPORTED
            return RunningCliLimits(session_id, profile, unsupported, (), None)
        seen: list[tuple[_Seen, str]] = []
        if terminal.claude is not None:
            key = (terminal.project_id, session_id)
            at, current = terminal.claude.read_observation()
            if current:
                self._claude[key] = (current, at)
            if key in self._claude:
                seen.append((self._claude[key], "statusline"))
        read: _AccountRead | None = None
        if launch is not None and fetch is not None:
            read = self._account((profile, launch.executable), launch, fetch)
            if read.updated_at is not None:
                seen.append(((read.windows, read.updated_at), "account_probe"))
        for (windows, observed), source in seen:
            self._save(profile, source, windows, observed)
        stored = self._snapshot(profile)
        if stored is not None:
            seen.append((stored, "snapshot"))
        best: _Seen | None = None
        for (windows, observed), _source in seen:
            fresh = _fresh(windows)
            if fresh and (best is None or observed > best[1]):
                best = (fresh, observed)
        if best is not None:
            return RunningCliLimits(session_id, profile, CliLimitStatus.READY,
                                    best[0], best[1] // 1000)
        probing = read is not None and not read.task.done()
        status = CliLimitStatus.WAITING if probing or terminal.claude is not None \
            else CliLimitStatus.UNAVAILABLE
        return RunningCliLimits(session_id, profile, status, (), None)

    def _save(
        self, profile: str, source: str, windows: tuple[CliQuotaWindow, ...], observed: int,
    ) -> None:
        if self._settings is None or not windows or self._saved.get((profile, source)) == observed:
            return
        save_windows(self._settings.connection, profile, source, windows, observed)
        self._saved[(profile, source)] = observed

    def _snapshot(self, profile: str) -> _Seen | None:
        """Windows saved by an earlier run, read once: live sources are newer afterwards."""
        if profile not in self._stored:
            found: _Seen | None = None
            if self._settings is not None:
                windows, observed = load_windows(self._settings.connection, profile)
                if windows and observed is not None:
                    found = (windows, observed)
            self._stored[profile] = found
        return self._stored[profile]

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
        self._stored.clear()


async def _fetch_observation(
    launch: LocalPtyLaunch, fetch: _Fetch,
) -> tuple[tuple[CliQuotaWindow, ...], int]:
    return await fetch(launch), time_ns() // 1_000_000


def _fresh(windows: tuple[CliQuotaWindow, ...]) -> tuple[CliQuotaWindow, ...]:
    now = time()
    return tuple(window for window in windows if window.resets_at is None or window.resets_at > now)
