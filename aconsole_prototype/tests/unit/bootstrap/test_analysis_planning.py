"""One inventory makes one plan, however many batches its checks take."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import final

import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.interfaces.outbound.extension_runner_protocol import RunJob, RunOutcome
from bootstrap import analysis_coordinator
from bootstrap.analysis_coordinator import AnalysisCoordinator
from domain.analysis.analysis_dto import CheckSpec, EnabledCheck, FileRecord, Target
from domain.analysis.analysis_enums import (
    CheckKind,
    CheckScope,
    CheckTrigger,
    FileState,
    RunState,
    TargetState,
)
from domain.analysis.check_keys import plan_checks
from infrastructure.persistence import analysis_queue_store as store

pytestmark = pytest.mark.thread_unsafe
_KEY = ("marks", "marks")


def _check(settings: str = "{}") -> EnabledCheck:
    return EnabledCheck("marks", "0" * 64, CheckSpec(
        "marks", "Marks", CheckKind.LINT, CheckScope.FILE, CheckTrigger.ON_CHANGE,
        ("**/*.py",), ("marks.toml",)), settings)


def _files(count: int, version: int = 1) -> dict[str, FileRecord]:
    names = ["marks.toml", *(f"m{number:05}.py" for number in range(count))]
    return {name: FileRecord(name, f"{version}{name}", 1, FileState.PARSED) for name in names}


@final
class _Runner:
    def __init__(self) -> None:
        self.jobs: list[RunJob] = []
        self.state = RunState.SUCCEEDED
        self.gate = asyncio.Event()
        self.gate.set()

    async def run(self, job: RunJob) -> RunOutcome:
        self.jobs.append(job)
        _ = await self.gate.wait()
        return RunOutcome(self.state, "test")


@final
class _Counts:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.plans = self.syncs = 0

        def plan(
            project: str, checks: tuple[EnabledCheck, ...], files: Mapping[str, FileRecord],
            inputs: Mapping[tuple[str, str], tuple[FileRecord, ...]],
        ) -> dict[store.TargetKey, Target]:
            self.plans += 1
            return plan_checks(project, checks, files, inputs)

        original = store.plan_targets

        def sync(
            connection: sqlite3.Connection, wanted: Mapping[store.TargetKey, Target],
        ) -> dict[store.TargetKey, Target]:
            self.syncs += 1
            return original(connection, wanted)

        monkeypatch.setattr(analysis_coordinator, "plan_checks", plan)
        monkeypatch.setattr(store, "plan_targets", sync)


async def _until(ready: Callable[[], bool]) -> None:
    async with asyncio.timeout(60):
        while not ready():
            await asyncio.sleep(0.01)


async def _states(rig: WorkspaceRig) -> dict[str, TargetState]:
    targets = await (await rig.resources()).writer.submit(store.load_targets)
    return {scope: target.state for (_, _, scope), target in targets.items()}


def test_fifty_batches_take_one_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            runner, counts = _Runner(), _Counts(monkeypatch)
            queue = AnalysisCoordinator(
                rig.project, (await rig.resources()).writer, runner, asyncio.Semaphore(4),
                lambda: None)
            queue.configure((_check(),))
            queue.publish(_files(10_000), 1)
            await _until(lambda: not queue.busy)
            assert (len(runner.jobs), counts.plans, counts.syncs) == (50, 1, 1)
            scopes = [record.path for job in runner.jobs for record in job.files]
            assert len(scopes) == len(set(scopes)) == 10_000
            assert all([item.path for item in job.inputs] == ["marks.toml"]
                       for job in runner.jobs)
            assert set((await _states(rig)).values()) == {TargetState.FRESH}

            queue.publish({**_files(10_000), **{"m00001.py": _files(1, 2)["m00000.py"]}}, 2)
            await _until(lambda: not queue.busy)
            queue.configure((_check('{"level": 2}'),))
            await _until(lambda: not queue.busy)
            assert (counts.plans, counts.syncs) == (3, 3)
            assert len(runner.jobs) == 50 + 1 + 50
            await queue.close()

    asyncio.run(scenario())


def test_a_late_result_keeps_its_old_key(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            runner = _Runner()
            runner.gate.clear()
            writer = (await rig.resources()).writer
            queue = AnalysisCoordinator(
                rig.project, writer, runner, asyncio.Semaphore(4), lambda: None)
            queue.configure((_check(),))
            queue.publish(_files(2), 1)
            await _until(lambda: len(runner.jobs) == 1)
            queue.publish({**_files(2), "m00000.py": _files(1, 2)["m00000.py"]}, 2)
            await _until(lambda: queue.planned_revision == 2)
            runner.gate.set()
            await _until(lambda: not queue.busy)
            # Only the file that changed is checked again, and the old report stays usable.
            assert [[item.digest for item in job.files] for job in runner.jobs] == [
                ["1m00000.py", "1m00001.py"], ["2m00000.py"]]
            queue.publish(_files(2), 3)
            await _until(lambda: not queue.busy)
            assert len(runner.jobs) == 2
            assert set((await _states(rig)).values()) == {TargetState.FRESH}
            await queue.close()

    asyncio.run(scenario())


def test_a_failure_waits_for_a_person(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            runner = _Runner()
            runner.state = RunState.UNAVAILABLE
            queue = AnalysisCoordinator(
                rig.project, (await rig.resources()).writer, runner, asyncio.Semaphore(4),
                lambda: None)
            queue.configure((_check(),))
            queue.publish(_files(500), 1)
            await _until(lambda: not queue.busy)
            # The obstacle is the same for every batch: one run answers for all of them.
            assert len(runner.jobs) == 1
            assert set((await _states(rig)).values()) == {TargetState.FAILED}
            runner.state = RunState.SUCCEEDED
            await queue.request(_KEY)
            await _until(lambda: not queue.busy)
            assert len(runner.jobs) == 1 + 3
            assert set((await _states(rig)).values()) == {TargetState.FRESH}
            await queue.close()

    asyncio.run(scenario())
