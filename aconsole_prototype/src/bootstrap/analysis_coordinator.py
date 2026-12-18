"""Schedule checks against the newest inventory and cap worker concurrency.

A new inventory or another choice of checks makes a new plan. The end of a run
changes only its own targets and takes the next batch from the same plan.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from functools import partial
from typing import final

from application.interfaces.outbound import extension_runner_protocol as port
from application.use_cases.make_run_job import make_job
from bootstrap.check_execution import CheckExecution
from domain.analysis.analysis_dto import EnabledCheck, FileRecord
from domain.analysis.analysis_enums import CheckKind as Kind
from domain.analysis.analysis_enums import CheckScope, CheckTrigger
from domain.analysis.check_keys import plan_checks, plan_inputs, tool_key
from domain.analysis.check_plan import CheckKey, CheckPlan
from infrastructure.persistence import analysis_queue_store as store
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_LOG = logging.getLogger(__name__)
_PER_PROJECT = 2
_BATCH = 200
_RETRY_S = 1.0


@final
class AnalysisCoordinator:
    def __init__(
        self, project_id: str, writer: SqliteWriterThread, runner: port.IExtensionRunner,
        slots: asyncio.Semaphore, changed: Callable[[], None],
    ) -> None:
        self._project = project_id
        self._writer = writer
        self._changed = changed
        self._execution = CheckExecution(
            project_id, writer, runner, slots, changed, lambda: self._targets)
        self._files: Mapping[str, FileRecord] = {}
        self._revision = 0
        self.planned_revision = 0
        self.checks: dict[CheckKey, EnabledCheck] = {}
        self._targets = CheckPlan()
        self._runs: dict[CheckKey, asyncio.Task[None]] = {}
        self._asked: set[CheckKey] = set()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._closed = self._planning = False

    @property
    def running(self) -> frozenset[CheckKey]:
        return frozenset(self._runs)

    @property
    def settled(self) -> bool:
        """Whether the targets describe the newest inventory and choice of checks."""
        return not self._wake.is_set() and not self._planning and self._revision > 0

    @property
    def busy(self) -> bool:
        """A run that waits for a slot of the daemon is work too."""
        return bool(self._runs) or self._planning or self._wake.is_set()

    @property
    def files(self) -> Mapping[str, FileRecord]:
        """The newest inventory taken over from the indexer."""
        return self._files

    def tools(self) -> dict[CheckKey, str]:
        return {key: tool_key(check) for key, check in self.checks.items()
                if check.spec.kind is not Kind.PROFILE}

    def publish(self, files: Mapping[str, FileRecord], revision: int) -> None:
        """Take over a new inventory from the indexer."""
        self._files, self._revision = files, revision
        self._poke()

    def configure(self, checks: tuple[EnabledCheck, ...]) -> None:
        """Take over the choice of checks; runs of another package or settings stop."""
        fresh = {check.key: check for check in checks}
        if self._task is not None and fresh == self.checks:
            return  # Another project or another package has changed.
        for key, task in self._runs.items():
            if fresh.get(key) != self.checks.get(key):
                _ = task.cancel()
        self._asked.intersection_update(key for key in fresh if fresh[key] == self.checks.get(key))
        self.checks = fresh
        self._poke()

    async def request(self, key: CheckKey) -> None:
        """Run a check now on a person's request: a manual one, or a failed one again."""
        if key in self._runs:
            return
        spec = self.checks[key].spec
        if spec.trigger is not CheckTrigger.MANUAL or spec.scope is CheckScope.FILE:
            await self._writer.submit(lambda connection: store.retry_failed(connection, *key))
            self._targets.retry(key)
        self._asked.add(key)
        self._start_runs()
        self._changed()

    async def close(self) -> None:
        self._closed = True
        tasks = [*self._runs.values(), *([self._task] if self._task else ())]
        for task in tasks:
            _ = task.cancel()
        _ = await asyncio.gather(*tasks, return_exceptions=True)

    def _poke(self) -> None:
        self._wake.set()
        if not self._closed and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._serve(), name=f"analysis-{self._project}")

    async def _serve(self) -> None:
        await self._writer.submit(store.recover)
        while True:
            _ = await self._wake.wait()
            try:
                await self._plan()
            except Exception:
                _LOG.exception("could not plan the checks of project %s", self._project)
                await asyncio.sleep(_RETRY_S)
                self._wake.set()
                continue
            self._start_runs()
            self._changed()

    async def _plan(self) -> None:
        self._wake.clear()
        if self._revision == 0:
            return
        self._planning = True
        checks, files, revision = tuple(self.checks.values()), self._files, self._revision
        inputs = await asyncio.to_thread(plan_inputs, checks, files)
        wanted = await asyncio.to_thread(plan_checks, self._project, checks, files, inputs)
        # Built before the writer goes on: a run that ends now finds the new plan.
        self._targets = await self._writer.submit(lambda connection: CheckPlan(
            store.plan_targets(connection, wanted).values(), inputs))
        self._planning, self.planned_revision = False, revision

    def _start_runs(self) -> None:
        """Jobs take their files here: the targets belong to exactly this inventory."""
        if self._closed or self._planning or self._wake.is_set() or not self.planned_revision:
            return  # Something newer is about to be planned.
        for key, check in self.checks.items():
            if len(self._runs) >= _PER_PROJECT:
                return
            asked, manual = key in self._asked, check.spec.trigger is CheckTrigger.MANUAL
            if key in self._runs or (manual and not asked):
                continue
            profile = check.spec.kind is Kind.PROFILE
            rerun = manual and check.spec.scope is CheckScope.PROJECT
            targets = self._targets.every(key) if rerun else \
                self._targets.waiting(key, _BATCH + 1)
            if len(targets) <= _BATCH:
                self._asked.discard(key)
            if (profile and asked) or targets:
                build = partial(make_job, check, targets[:_BATCH], self._files,
                                self._targets.inputs[key], self._revision)
                task = asyncio.create_task(self._execution.run(build, targets[:_BATCH]))
                self._runs[key] = task
                task.add_done_callback(lambda _, ended=key: self._ended(ended))

    def _ended(self, key: CheckKey) -> None:
        del self._runs[key]
        self._start_runs()
        if not self._closed:
            self._changed()
