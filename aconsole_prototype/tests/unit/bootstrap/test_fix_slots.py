"""Several fixes at once: slots per batch, one fix per file, a stable copy folder per slot."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast, final

import pytest

from bootstrap import fix_checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.finding_fixes import FindingFixes
from bootstrap.fix_slots import FixSlots
from bootstrap.fix_steps import FixSteps
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem, FixTarget
from contracts.fix_batch_dto import FixBatch
from infrastructure.persistence.fix_event_log import FixEventLog

pytestmark = pytest.mark.thread_unsafe


def _item(name: str, path: str, batch: str = "b") -> FixItem:
    target = FixTarget(extension_id="ruff", check_id="lint", rule="S603", path=path, line=1,
                       message="m")
    return FixItem(fix_id=name, state="queued", method="model", target=target, batch_id=batch,
                   attempt_id=f"{name}_1")


def _batch(parallel: int, name: str = "b") -> FixBatch:
    return FixBatch(batch_id=name, title="t", created_at_ms=1, method="model", parallel=parallel)


def test_a_batch_runs_as_many_as_it_asks_and_never_one_file_twice() -> None:
    async def body() -> None:
        slots = FixSlots()
        queued = [_item("a", "x.py"), _item("b", "x.py"), _item("c", "y.py"), _item("d", "z.py"),
                  _item("e", "w.py")]
        picked = slots.pick(queued, {"b": _batch(3)})
        assert [(item.fix_id, slot) for item, slot in picked] == [("a", 0), ("c", 1), ("d", 2)]
        done = asyncio.Event()

        async def wait(item: FixItem) -> FixItem:
            _ = await done.wait()
            return item

        for item, slot in picked:
            slots.hold(item, slot, asyncio.create_task(wait(item)))
        assert slots.pick(queued[1:], {"b": _batch(3)}) == []
        slots.free("a")
        again = slots.pick([queued[1], queued[4]], {"b": _batch(3)})
        assert [(item.fix_id, slot) for item, slot in again] == [("b", 0)]
        assert len(slots.of_batch("b")) == 2 and slots.of_batch("other") == []
        done.set()
        await asyncio.gather(*slots.tasks.values())

    asyncio.run(body())


def test_one_at_a_time_when_the_batch_is_old_or_says_so() -> None:
    slots = FixSlots()
    queued = [_item("a", "x.py", "old"), _item("b", "y.py", "old")]
    assert len(slots.pick(queued, {})) == 1
    assert len(slots.pick(queued, {"old": _batch(1, "old")})) == 1


def test_the_activity_of_each_attempt_is_its_own(tmp_path: Path) -> None:
    shown: list[object] = []
    steps = FixSteps(FixEventLog(tmp_path), shown.append)
    steps.begin("a_1")
    steps.seen("a_1", "читает a.py")
    steps.seen("b_1", "читает b.py")
    assert steps.activity("a_1")[-1].endswith("читает a.py")
    assert steps.activity("b_1")[-1].endswith("читает b.py")
    ended = steps.end(_item("a", "a.py"), "failed", "нет")
    assert ended.activity[-1].endswith("читает a.py") and steps.activity("a_1") == ()


@final
class _Worker:
    """Runs a fix by waiting a little; remembers how many ran at once and in which slot."""

    def __init__(self, steps: FixSteps) -> None:
        self.steps = steps
        self.now = 0
        self.most = 0
        self.slots: set[int] = set()

    async def run(self, item: FixItem, agent: object, slot: int = 0) -> FixItem:
        del agent
        self.now += 1
        self.most = max(self.most, self.now)
        self.slots.add(slot)
        await asyncio.sleep(0.05)
        self.now -= 1
        return self.steps.end(item, "skipped", "test")


def test_the_queue_runs_a_batch_in_parallel(tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_settle(_: object) -> bool:
        return False

    monkeypatch.setattr(fix_checks, "settle", no_settle)

    async def body() -> None:
        fixes = FindingFixes(tmp_path, cast(ProjectAnalysis, object()),
                             cast(ExtensionServices, object()), tmp_path / "fixes",
                             lambda: None, lambda _: None)
        worker = _Worker(fixes.steps)
        fixes._worker = worker  # pyright: ignore[reportAttributeAccessIssue, reportPrivateUsage]
        targets = tuple(_item(f"f{index}", f"m{index}.py").target for index in range(6))
        batch, added, _ = fixes.add(targets, "model", "", "", parallel=3)
        assert added == 6
        async with asyncio.timeout(10):
            while any(item.state in ("queued", "running") for item in fixes.batch_items(batch)):
                await asyncio.sleep(0.01)
        assert worker.most == 3 and worker.slots == {0, 1, 2}
        await fixes.close()

    asyncio.run(body())
