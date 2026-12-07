"""Open E3 only for one explicit diagnostic command.

The lifecycle owns no process while idle. ``run_diagnostics`` first confirms
the project's published E1, then creates one E3 owner for that command and
obtains I18 through ``ExecutionServices.analysis()`` (or an injected runner).
``RunCiProfile`` receives the verified profile, AnalysisTarget, and one
absolute monotonic deadline.

The worker task is registered before it runs and removed in ``finally``, so
success, failure, timeout, and cancellation all leave an empty task registry
and no live E3 owner. The ``stop`` hook can be registered as
``ProjectLifecycle.release_e3``; that lifecycle calls it before ``release_e2``,
so E3 is gone before E2 begins its own cleanup.

Gate jobs stay with I15/I22: this module never reserves receipts, reads job
rows, or starts E3 for a snapshot or a normal project query.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import final

from application.interfaces.outbound.ci_profile_runner_protocol import ICiProfileRunner
from bootstrap.diagnostic_lifecycle_dto import DiagnosticRequest
from bootstrap.diagnostic_lifecycle_gates import DiagnosticGates
from bootstrap.diagnostic_lifecycle_owner import E3Owner
from bootstrap.diagnostic_lifecycle_protocol import AnalysisServices, ProjectGate
from bootstrap.diagnostic_lifecycle_support import (
    DIAGNOSTIC_FEATURE,
    confirm_project,
    confirmed_deadline,
    confirmed_project_id,
    confirmed_request,
    execute_profile,
    publish_failure,
    publish_stopped,
    select_runner,
    settle,
    timed_out_report,
)
from bootstrap.feature_registry import FeatureRegistry
from bootstrap.feature_registry import features as default_features
from bootstrap.ingest_dto import FeatureStatus
from domain.quality.ci_profile_report_dto import CiProfileReport


@final
class DiagnosticLifecycle:
    """Project-scoped owner of on-demand E3 profile commands."""

    def __init__(
        self,
        services: AnalysisServices | None = None,
        projects: ProjectGate | None = None,
        *,
        runner: ICiProfileRunner | None = None,
        runner_factory: Callable[[], ICiProfileRunner] | None = None,
        registry: FeatureRegistry | None = None,
    ) -> None:
        self._services: AnalysisServices | None = services
        self._projects: ProjectGate | None = projects
        self._runner: ICiProfileRunner | None = runner
        self._runner_factory: Callable[[], ICiProfileRunner] | None = runner_factory
        self._registry: FeatureRegistry = default_features if registry is None else registry
        self._gates: DiagnosticGates = DiagnosticGates()
        self._owners: dict[str, E3Owner] = {}
        self._tasks: dict[str, asyncio.Task[CiProfileReport]] = {}

    @property
    def status(self) -> FeatureStatus:
        """The published E3 state read by snapshots without opening a worker."""
        return self._registry.status(DIAGNOSTIC_FEATURE)

    @property
    def active_project_ids(self) -> tuple[str, ...]:
        """The projects whose explicit diagnostic command is still running."""
        return tuple(sorted(self._owners))

    @property
    def pending_tasks(self) -> tuple[asyncio.Task[CiProfileReport], ...]:
        """The live E3 tasks; empty after every terminal command."""
        return tuple(task for task in self._tasks.values() if not task.done())

    def task_count(self, project_id: str | None = None) -> int:
        """Count live diagnostic workers, optionally for one project."""
        if project_id is None:
            return len(self.pending_tasks)
        task = self._tasks.get(project_id)
        return 0 if task is None or task.done() else 1

    def is_open(self, project_id: str) -> bool:
        """Report whether one project currently owns an E3 worker."""
        return confirmed_project_id(project_id) in self._owners

    async def run(
        self,
        request: DiagnosticRequest,
        *,
        deadline: float,
    ) -> CiProfileReport:
        """Run one profile request and release its E3 worker on every exit."""
        return await self.run_diagnostics(request, deadline=deadline)

    async def run_diagnostics(
        self,
        request: DiagnosticRequest,
        *,
        deadline: float,
    ) -> CiProfileReport:
        """Confirm the project, run I18 once, and return its ordered report."""
        safe = confirmed_request(request)
        at = confirmed_deadline(deadline)
        confirm_project(self._projects, safe.project_id)
        project_id = safe.project_id
        async with self._gates[project_id]:
            owner = self._open(project_id)
            task = asyncio.create_task(
                execute_profile(owner.runner, safe, at),
                name=f"diagnostics:{project_id}",
            )
            owner.task = task
            self._tasks[project_id] = task
            failure: BaseException | None = None
            try:
                async with asyncio.timeout_at(at):
                    report = await task
            except TimeoutError:
                await settle(task)
                return timed_out_report(safe.profile)
            except asyncio.CancelledError:
                await settle(task)
                raise
            except BaseException as error:
                failure = error
                raise
            finally:
                self._finish(project_id, failure)
            return report

    async def stop(self, project_id: str) -> None:
        """Release the project's E3 worker before E2 receives its stop hook."""
        safe = confirmed_project_id(project_id)
        task = self._tasks.get(safe)
        if task is None:
            owner = self._owners.get(safe)
            task = None if owner is None else owner.task
        if task is not None:
            await settle(task)
        _ = self._owners.pop(safe, None)
        _ = self._tasks.pop(safe, None)
        publish_stopped(self._registry)

    async def stop_all(self) -> None:
        """Release every live E3 worker in stable project order."""
        for project_id in self.active_project_ids:
            await self.stop(project_id)

    async def close_before(self, deadline: float) -> None:
        """Release E3 before the daemon-wide shutdown deadline."""
        del deadline
        await self.stop_all()

    def _open(self, project_id: str) -> E3Owner:
        runner = select_runner(
            self._services,
            runner=self._runner,
            factory=self._runner_factory,
        )
        owner = E3Owner(project_id=project_id, runner=runner)
        self._owners[project_id] = owner
        _ = self._registry.mark_starting(DIAGNOSTIC_FEATURE)
        return owner

    def _finish(self, project_id: str, failure: BaseException | None) -> None:
        _ = self._owners.pop(project_id, None)
        _ = self._tasks.pop(project_id, None)
        if failure is None:
            publish_stopped(self._registry)
        else:
            publish_failure(self._registry, failure)


__all__ = [
    "AnalysisServices",
    "DiagnosticRequest",
    "DiagnosticLifecycle",
    "ICiProfileRunner",
    "ProjectGate",
]
