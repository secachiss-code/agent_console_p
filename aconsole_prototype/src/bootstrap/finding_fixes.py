"""The queue of fixes of one project: batches, several fixes at once, pause, stop and retry.

A start makes a batch with a fixed scope; a finding already waiting in another
batch stays there. A retry is a new attempt of the same fix, so the batch's
total never grows. The history lives beside the state database and survives
restarts: a fix that was running is marked interrupted, a written change that
was not confirmed yet is confirmed again once the checks run.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import final, override

import msgspec

from bootstrap import fix_checks as checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.fix_agent_dto import Agent
from bootstrap.fix_agent_hold import claim
from bootstrap.fix_apply import FixApply
from bootstrap.fix_batch_views import OPEN, batch_view
from bootstrap.fix_launch import FixLaunches
from bootstrap.fix_model_slots import FixModelSlots
from bootstrap.fix_queue_commands import FixQueueCommands, ended
from bootstrap.fix_slots import AUTO_EXTRA, FixSlots
from bootstrap.fix_steps import FixSteps, now_ms
from bootstrap.fix_usage import FixUsage
from bootstrap.fix_worker import FixWorker
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem, TrendPoint
from infrastructure.persistence.fix_event_log import FixEventLog
from infrastructure.persistence.fix_history import FixHistory

_LOG = logging.getLogger(__name__)
_NOTICE_S = 0.4


@final
class FindingFixes(FixQueueCommands):
    def __init__(
        self, root: Path, analysis: ProjectAnalysis, extensions: ExtensionServices, folder: Path,
        notify: Callable[[], object], agent: Callable[[str], Agent | None],
        launches: FixLaunches | None = None,
        usage: Callable[[], FixUsage | None] = lambda: None,
        model_limit: Callable[[], int] = lambda: 2, project: str = "",
    ) -> None:
        """``agent`` finds the CLI of a registered profile; ``model_limit`` says how many
        agents may work at once."""
        super().__init__(FixHistory(folder), FixEventLog(folder))
        self._notify = notify
        self._notice: asyncio.TimerHandle | None = None
        self._agent = agent
        self._analysis = analysis
        self.steps = FixSteps(self.events, self._show)
        self._apply = FixApply(root, analysis, extensions, self.history, self.steps)
        self._project = project
        self.models = FixModelSlots(model_limit, project)
        self._worker = FixWorker(root, analysis, extensions, self.steps, self._apply,
                                 launches or FixLaunches(lambda _: None),
                                 usage, self._settled, self.models)
        self.paused = False
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._slots = FixSlots()
        self._ran = False
        self._confirming = False
        for item in tuple(self.history.items.values()):
            if item.state in OPEN:
                self.history.save(ended(item, "cancelled", "Прервано: AConsole был остановлен"))
        if self.pending_confirmations():
            self._start()
        claim(project, ())

    @property
    def busy(self) -> bool:
        return len(self._slots) > 0 or any(
            item.state == "queued" and self._runnable(item) for item in self.history.items.values())

    async def apply(self, fix_id: str) -> FixItem:
        item = self._decided(fix_id, "applied", "applied_pending_check")
        return item if item.state != "review" else await self._apply.apply(item)

    def discard(self, fix_id: str) -> FixItem:
        item = self._decided(fix_id, "discarded")
        return item if item.state != "review" else self.steps.end(item, "discarded", "Отклонено")

    async def recheck(self, fix_id: str) -> FixItem:
        item = self.history.items.get(fix_id)
        if item is None or item.state not in ("applied_unconfirmed", "applied_pending_check"):
            raise ValueError("Перепроверить можно только применённое изменение")
        if not await checks.settle(self._analysis):
            return self.steps.end(item, "applied_unconfirmed", "Проверки не закончились вовремя")
        return await self._apply.confirm(item)

    async def close(self) -> None:
        claim(self._project, ())
        if self._notice is not None:
            self._notice.cancel()
        tasks: list[asyncio.Task[object]] = [*self._slots.tasks.values()]
        if self._task is not None:
            tasks.append(self._task)
        for task in tasks:
            _ = task.cancel()
        _ = await asyncio.wait(tasks) if tasks else None

    @override
    def _activity(self, attempt: str) -> tuple[str, ...]:
        return self.steps.activity(attempt)

    @override
    def _stop_running(self, batch_id: str) -> None:
        for task in self._slots.of_batch(batch_id):
            _ = task.cancel()

    @override
    def _start(self) -> None:
        self._wake.set()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._serve(), name="finding-fixes")

    async def _serve(self) -> None:
        while True:
            self._wake.clear()
            queued = [item for item in self.history.items.values()
                      if item.state == "queued" and self._runnable(item)]
            for item, slot in self._slots.pick(queued, self.models.limit + AUTO_EXTRA):
                task = asyncio.create_task(self._run_one(item, slot), name=f"fix-{item.fix_id}")
                self._slots.hold(item, slot, task)
            if not self._slots:
                if self._ran or self.pending_confirmations():
                    self._ran = False
                    if await checks.settle(self._analysis):
                        await self._settled()
                    continue  # Fixes may have been asked for meanwhile.
                _ = await self._wake.wait()
                continue
            waker = asyncio.create_task(self._wake.wait())
            try:
                _ = await asyncio.wait([waker, *self._slots.tasks.values()],
                                       return_when=asyncio.FIRST_COMPLETED)
            finally:
                _ = waker.cancel()

    async def _run_one(self, queued: FixItem, slot: int) -> FixItem:
        self._ran = True
        try:
            return await self._worker.run(queued, self._agent(queued.profile_id), slot)
        except asyncio.CancelledError:
            latest = self.history.items[queued.fix_id]
            if latest.state in OPEN:
                _ = self.steps.end(latest, "cancelled", "Остановлено")
            raise
        except Exception as error:
            _LOG.exception("fix %s failed", queued.fix_id)
            return self.steps.end(self.history.items[queued.fix_id], "failed", str(error))
        finally:
            self._slots.free(queued.fix_id)
            self._finish_batches()
            self._wake.set()

    async def _settled(self) -> None:
        """The checks caught up: measure the project and confirm written changes."""
        totals = (await self._analysis.read.status(None)).totals
        self.history.measure(TrendPoint(at_ms=now_ms(), errors=totals.errors,
                                        warnings=totals.warnings))
        if self._confirming:
            return
        self._confirming = True
        try:
            for item in self.pending_confirmations():
                _ = await self._apply.confirm(item)
        finally:
            self._confirming = False

    def _finish_batches(self) -> None:
        for batch in tuple(self.history.batches.values()):
            if batch.finished_at_ms or batch.stopped:
                continue
            view = batch_view(batch, self.batch_items(batch.batch_id))
            if view.state in ("done", "review"):
                self.history.save_batch(msgspec.structs.replace(batch, finished_at_ms=now_ms()))

    @override
    def _show(self, item: FixItem | None) -> None:
        """Save at once, announce at most every 0.4 s: a burst of CLI lines is one notice."""
        if item is not None:
            self.history.save(item)
        claim(self._project, self.busy_profiles())  # The freeze follows every change at once.
        if self._notice is None:
            self._notice = asyncio.get_running_loop().call_later(_NOTICE_S, self._send)

    def _send(self) -> None:
        if self._notice is not None:
            self._notice.cancel()
            self._notice = None
        _ = self._notify()

