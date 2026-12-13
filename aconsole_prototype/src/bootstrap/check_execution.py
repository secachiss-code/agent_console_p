"""Run one batch of a check and record what came of it."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from typing import final
from uuid import uuid4

from application.interfaces.outbound import extension_runner_protocol as port
from domain.analysis.analysis_dto import Run, Target
from domain.analysis.analysis_enums import CheckScope, RunState, TargetState
from domain.analysis.check_keys import by_scope
from domain.analysis.check_plan import CheckPlan
from infrastructure.persistence import analysis_queue_store as store
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_LOG = logging.getLogger(__name__)
_RETRY_S = 1.0


@final
class CheckExecution:
    """``plan`` gives the newest targets at the moment a run ends."""

    def __init__(
        self, project_id: str, writer: SqliteWriterThread, runner: port.IExtensionRunner,
        slots: asyncio.Semaphore, changed: Callable[[], None], plan: Callable[[], CheckPlan],
    ) -> None:
        self._project = project_id
        self._writer = writer
        self._runner = runner
        self._slots = slots
        self._changed = changed
        self._plan = plan

    async def run(
        self, build: Callable[[], port.RunJob], targets: list[Target],
    ) -> None:
        try:
            await self._run(await asyncio.to_thread(build), targets)
        except Exception:
            _LOG.exception("could not record a run in project %s", self._project)
            await asyncio.sleep(_RETRY_S)

    async def _run(self, job: port.RunJob, targets: list[Target]) -> None:
        check, spec = job.check, job.check.spec
        async with self._slots:
            run = Run(f"run_{uuid4().hex}", *check.key, spec.kind, check.package_sha256,
                      job.revision, spec.trigger, RunState.RUNNING, len(job.files), _now())
            await self._writer.submit(lambda connection: store.start_run(connection, run))
            self._changed()
            try:
                outcome = await self._runner.run(job)
            except asyncio.CancelledError:
                await asyncio.shield(self._finish(run, spec.scope, targets, port.RunOutcome(
                    RunState.CANCELLED, "The check was stopped")))
                raise
            except Exception as error:
                _LOG.exception("check %s failed", check.key)
                outcome = port.RunOutcome(RunState.FAILED, f"AConsole could not run it: {error}")
            await self._finish(run, spec.scope, targets, outcome)
        if outcome.changed:
            await asyncio.sleep(_RETRY_S)

    async def _finish(
        self, run: Run, scope: CheckScope, targets: list[Target], outcome: port.RunOutcome,
    ) -> None:
        if outcome.state is RunState.UNAVAILABLE:
            # The next batch would meet the same obstacle.
            targets = self._plan().waiting((run.extension_id, run.check_id))
        done = replace(run, state=outcome.state, finished_at_ms=_now(), reason=outcome.reason,
                       measurement=outcome.report.measurement)
        await self._writer.submit(lambda connection: store.finish_run(
            connection, done, targets, by_scope(scope, outcome.report.findings)))
        if outcome.state is not RunState.CANCELLED:
            succeeded = outcome.state is RunState.SUCCEEDED
            self._plan().finish(targets, TargetState.FRESH if succeeded else TargetState.FAILED,
                                 run.run_id)
        self._changed()


def _now() -> int:
    return time.time_ns() // 1_000_000
