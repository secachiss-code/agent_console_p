"""A check that waits for an analyzer slot of the daemon keeps its project busy."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.interfaces.outbound.extension_runner_protocol import RunJob, RunOutcome
from bootstrap.analysis_coordinator import AnalysisCoordinator
from domain.analysis.analysis_dto import CheckSpec, EnabledCheck, FileRecord
from domain.analysis.analysis_enums import (
    CheckKind,
    CheckScope,
    CheckTrigger,
    FileState,
    RunState,
)

pytestmark = pytest.mark.thread_unsafe


class _Runner:
    async def run(self, job: RunJob) -> RunOutcome:
        del job
        return RunOutcome(RunState.UNAVAILABLE, "test")


def test_waiting_for_a_slot_is_work(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            writer = (await rig.resources()).writer
            slots = asyncio.Semaphore(0)
            queue = AnalysisCoordinator(rig.project, writer, _Runner(), slots, lambda: None)
            assert not queue.busy
            check = EnabledCheck("marks", "0" * 64, CheckSpec(
                "marks", "Marks", CheckKind.LINT, CheckScope.FILE,
                CheckTrigger.ON_CHANGE, ("*.py",)))
            queue.configure((check,))
            queue.publish({"a.py": FileRecord("a.py", "1" * 64, 1, FileState.PARSED)}, 1)
            async with asyncio.timeout(10):
                while not queue.running:
                    await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            assert queue.busy and queue.running == {("marks", "marks")}
            slots.release()
            async with asyncio.timeout(10):
                while queue.busy:
                    await asyncio.sleep(0.01)
            await queue.close()

    asyncio.run(scenario())
