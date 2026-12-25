"""Warn about projects nobody uses and close them when the warning ends.

``tick`` decides without an await, and so does every admission of a command in
``BrowserProjects``. Both run on the event loop of the daemon, so this is the
one lock of a project: a launch or a task that was accepted is already counted
when the last check runs, and one that comes later is refused.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable
from typing import final

from bootstrap.project_entry_dto import ProjectEntry, ProjectHooks, ProjectPhase

IDLE_S = 15 * 60.0
WARNING_S = 60.0
_TICK_S = 1.0

PASSIVE = frozenset({
    "app.snapshot", "events.catchup", "stream.subscribe", "pty.status", "pty.subscribe",
    "pty.runningLimits", "pty.resize", "approval.pending", "approval.config",
    "analysis.status", "analysis.findings", "analysis.runs", "analysis.fileContext",
    "analysis.groups", "analysis.snippet", "fix.queue", "fix.detail", "fix.batch", "fix.events",
    "fix.profiles", "fix.models", "fix.preview",
    "extension.list", "workspace.readPanel", "web.list", "web.read", "web.pending", "concept.read",
    "usage.read", "usage.events", "web.usage",
})
"""Sent by an open page on its own. Everything else is an action of a person."""


@final
class ProjectIdle:
    def __init__(
        self, hooks: ProjectHooks, entries: Callable[[], Iterable[ProjectEntry]],
        close: Callable[[ProjectEntry], object], clock: Callable[[], float],
    ) -> None:
        self._hooks = hooks
        self._entries = entries
        self._close = close
        self.clock = clock
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._repeat(), name="project-idle")

    def stop(self) -> None:
        if self._task is not None:
            _ = self._task.cancel()

    def busy(self, entry: ProjectEntry) -> bool:
        """Agents, their exits, running or ready tasks, commands and accepted writes."""
        return entry.work > 0 or self._hooks.agents_busy(entry.project_id) \
            or entry.workspace.busy()

    def touch(self, entry: ProjectEntry) -> None:
        """A person used the project: a new full interval starts."""
        entry.touched = self.clock()
        if entry.phase is ProjectPhase.WARNING:
            self._resume(entry)

    def tick(self) -> None:
        now = self.clock()
        for entry in tuple(self._entries()):
            if entry.phase is ProjectPhase.OPEN:
                if now - entry.touched >= IDLE_S and not self.busy(entry):
                    self._warn(entry, now)
            elif entry.phase is ProjectPhase.WARNING:
                if self.busy(entry):
                    self._resume(entry)
                elif entry.closes_at is not None and now >= entry.closes_at:
                    _ = self._close(entry)

    def _warn(self, entry: ProjectEntry, now: float) -> None:
        entry.phase = ProjectPhase.WARNING
        entry.closes_at = now + WARNING_S
        entry.closes_at_ms = time.time_ns() // 1_000_000 + int(WARNING_S * 1000)
        entry.workspace.pause(True)
        _ = self._hooks.changed()

    def _resume(self, entry: ProjectEntry) -> None:
        entry.phase = ProjectPhase.OPEN
        entry.closes_at = entry.closes_at_ms = None
        entry.workspace.pause(False)
        _ = self._hooks.changed()

    async def _repeat(self) -> None:
        while True:
            await asyncio.sleep(_TICK_S)
            self.tick()
