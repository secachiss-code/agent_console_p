"""The queue of fixes of one project: one at a time, with pause, stop and retry.

The history lives beside the state database and survives restarts; a fix that
was running when AConsole stopped is shown as cancelled.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import final
from uuid import uuid4

import msgspec

from bootstrap import fix_checks as checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.fix_agent_dto import Agent
from bootstrap.fix_worker import FixWorker, now_ms
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem, FixQueue, FixTarget, TrendPoint
from infrastructure.persistence.fix_history import FixHistory

_LOG = logging.getLogger(__name__)
_OPEN = ("queued", "running")


@final
class FindingFixes:
    def __init__(
        self, root: Path, analysis: ProjectAnalysis, extensions: ExtensionServices, folder: Path,
        notify: Callable[[], object], agent: Callable[[str], Agent | None],
    ) -> None:
        """``agent`` finds the CLI of a registered profile."""
        self.history = FixHistory(folder)
        self._notify = notify
        self._agent = agent
        self._analysis = analysis
        self._worker = FixWorker(root, analysis, extensions, self.history, self._show,
                                 self._measure)
        self._paused = False
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._current: asyncio.Task[FixItem] | None = None
        self._current_ran = False
        for item in tuple(self.history.items.values()):
            if item.state in _OPEN:
                self.history.save(_ended(item, "cancelled", "AConsole was stopped"))

    def add(self, targets: tuple[FixTarget, ...], method: str, profile: str, model: str) -> int:
        """Queue fixes of findings not already waiting; the answer is how many were queued."""
        waiting = {_name(item.target) for item in self.history.items.values()
                   if item.state in _OPEN}
        added = 0
        for target in targets:
            if _name(target) in waiting:
                continue
            waiting.add(_name(target))
            fix_id = f"fix_{uuid4().hex[:16]}"
            self.history.save(FixItem(fix_id=fix_id, state="queued", method=method,
                                      target=target, profile_id=profile, model=model,
                                      created_at_ms=now_ms()))
            added += 1
        self._start()
        return added

    def control(self, action: str) -> None:
        if action == "pause":
            self._paused = True
        elif action == "resume":
            self._paused = False
        elif action == "stop":
            for item in tuple(self.history.items.values()):
                if item.state == "queued":
                    self.history.save(_ended(item, "cancelled", "Остановлено"))
            if self._current is not None:
                _ = self._current.cancel()
        elif action == "retry":
            for item in tuple(self.history.items.values()):
                if item.state in ("failed", "cancelled"):
                    self.history.save(msgspec.structs.replace(
                        item, state="queued", reason="", step="", stage="", finished_at_ms=0,
                        started_at_ms=0, created_at_ms=now_ms()))
            self._paused = False
        self._start()
        self._show(None)

    async def apply(self, fix_id: str) -> FixItem:
        item = self._review(fix_id)
        return await self._worker.apply(item)

    def discard(self, fix_id: str) -> FixItem:
        item = _ended(self._review(fix_id), "discarded", "Отклонено")
        self._show(item)
        return item

    def view(self, limit: int) -> FixQueue:
        items = list(self.history.items.values())
        counts = Counter(item.state for item in items)
        state = "paused" if self._paused and counts["queued"] else \
            "running" if counts["running"] or counts["queued"] else "idle"
        items = [msgspec.structs.replace(item, activity=tuple(self._worker.activity))
                 if item.state == "running" else item for item in items]
        waiting = [item.created_at_ms for item in items if item.state in _OPEN]
        batch = [item for item in items if waiting and item.created_at_ms >= min(waiting)]
        return FixQueue(state=state, counts=dict(counts), total=len(items),
                        items=tuple(reversed(items[-limit:])), batch_total=len(batch),
                        batch_done=sum(item.state not in _OPEN for item in batch),
                        trend=tuple(self.history.trend))

    async def close(self) -> None:
        if self._task is not None:
            _ = self._task.cancel()
            _ = await asyncio.gather(self._task, return_exceptions=True)

    def _review(self, fix_id: str) -> FixItem:
        item = self.history.items.get(fix_id)
        if item is None or item.state != "review":
            raise ValueError("This fix is not waiting for a decision")
        return item

    def _start(self) -> None:
        self._wake.set()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._serve(), name="finding-fixes")

    async def _serve(self) -> None:
        while True:
            queued = next((item for item in self.history.items.values()
                           if item.state == "queued"), None)
            if queued is None or self._paused:
                if queued is None and self._current_ran:
                    self._current_ran = False
                    if await checks.settle(self._analysis):
                        await self._measure()
                    continue  # Fixes may have been asked for meanwhile.
                self._wake.clear()
                _ = await self._wake.wait()
                continue
            self._current_ran = True
            self._current = asyncio.create_task(
                self._worker.run(queued, self._agent(queued.profile_id)))
            try:
                _ = await self._current
            except asyncio.CancelledError:
                latest = self.history.items[queued.fix_id]
                if latest.state in _OPEN:
                    self._show(_ended(latest, "cancelled", "Остановлено"))
                if self._current.cancelled() and not _cancelling():
                    continue
                raise
            except Exception as error:
                _LOG.exception("fix %s failed", queued.fix_id)
                self._show(_ended(self.history.items[queued.fix_id], "failed", str(error)))
            finally:
                self._current = None

    async def _measure(self) -> None:
        totals = (await self._analysis.read.status(None)).totals
        self.history.measure(TrendPoint(at_ms=now_ms(), errors=totals.errors,
                                        warnings=totals.warnings))

    def _show(self, item: FixItem | None) -> None:
        if item is not None:
            self.history.save(item)
        _ = self._notify()


def _cancelling() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def _ended(item: FixItem, state: str, reason: str) -> FixItem:
    return msgspec.structs.replace(item, state=state, step="", reason=reason,
                                   finished_at_ms=now_ms())


def _name(target: FixTarget) -> tuple[str, str, str, str, int, str]:
    return (target.extension_id, target.check_id, target.rule, target.path, target.line,
            target.message)
