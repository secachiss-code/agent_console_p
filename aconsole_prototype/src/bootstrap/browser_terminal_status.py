"""Project-scoped list of running terminal processes and their usage windows."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from time import time

from bootstrap.browser_terminal_entry import BrowserTerminal
from bootstrap.settings_lease import SettingsLease
from contracts.cli_limits_dto import CliLimitStatus, CliQuotaWindow, RunningCliLimits
from infrastructure.agents.codex_account_limits import fetch_codex_limits
from infrastructure.persistence.usage_source_store import save_sources


@dataclass(slots=True)
class _CodexRead:
    task: asyncio.Task[tuple[CliQuotaWindow, ...]]
    started_at: float


class BrowserTerminalLimits:
    def __init__(self, settings: SettingsLease) -> None:
        self._codex: dict[Path, _CodexRead] = {}
        self._settings: SettingsLease = settings

    def list(
        self, project: str, terminals: Iterable[tuple[str, BrowserTerminal]],
    ) -> tuple[RunningCliLimits, ...]:
        running = [(session_id, terminal) for session_id, terminal in terminals
                   if terminal.project_id == project and terminal.running]
        self._remember_usage(project, running)
        return tuple(self._entry(session_id, terminal) for session_id, terminal in running)

    def _remember_usage(self, project: str, running: list[tuple[str, BrowserTerminal]]) -> None:
        """Persist newly found provider logs so the Tokens panel can read them later."""
        claimed = frozenset(source.path for _, terminal in running for source in terminal.usage)
        for session_id, terminal in running:
            known = terminal.usage
            sources = terminal.usage_sources(session_id, claimed)
            if sources != known:
                with self._settings.connection as settings:
                    _ = save_sources(settings, project, session_id, sources)

    def _entry(self, session_id: str, terminal: BrowserTerminal) -> RunningCliLimits:
        status = CliLimitStatus.UNSUPPORTED
        windows: tuple[CliQuotaWindow, ...] = ()
        launch = terminal.launch
        if terminal.claude is not None:
            windows = _fresh(terminal.claude.read())
            status = CliLimitStatus.READY if windows else CliLimitStatus.WAITING
        elif launch is not None and launch.executable.stem.lower() == "codex":
            previous = self._codex.get(launch.executable)
            now = asyncio.get_running_loop().time()
            if previous is None or now - previous.started_at >= 60:
                previous = _CodexRead(asyncio.create_task(fetch_codex_limits(launch)), now)
                self._codex[launch.executable] = previous
            if not previous.task.done():
                status = CliLimitStatus.WAITING
            elif not previous.task.cancelled():
                windows = _fresh(previous.task.result())
                status = CliLimitStatus.READY if windows else CliLimitStatus.UNAVAILABLE
        return RunningCliLimits(session_id, terminal.profile, status, windows)

    async def close(self) -> None:
        tasks = tuple(read.task for read in self._codex.values())
        for task in tasks:
            if not task.done():
                _ = task.cancel()
        _ = await asyncio.gather(*tasks, return_exceptions=True)
        self._codex.clear()


def _fresh(windows: tuple[CliQuotaWindow, ...]) -> tuple[CliQuotaWindow, ...]:
    now = time()
    return tuple(window for window in windows if window.resets_at is None or window.resets_at > now)
