"""Several fixes at once: slots per batch, one fix per file, a stable copy folder per slot."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast, final

import pytest

from bootstrap import fix_checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.finding_fixes import FindingFixes
from bootstrap.fix_agent_hold import claim, held, refusal
from bootstrap.fix_model_slots import FixModelSlots
from bootstrap.fix_slots import FixSlots
from bootstrap.fix_steps import FixSteps
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem, FixTarget
from infrastructure.persistence.fix_event_log import FixEventLog

pytestmark = pytest.mark.thread_unsafe


def _item(name: str, path: str, batch: str = "b") -> FixItem:
    target = FixTarget(extension_id="ruff", check_id="lint", rule="S603", path=path, line=1,
                       message="m")
    return FixItem(fix_id=name, state="queued", method="model", target=target, batch_id=batch,
                   attempt_id=f"{name}_1")


def test_more_fixes_run_than_agents_but_never_one_file_twice() -> None:
    async def body() -> None:
        slots = FixSlots()
        queued = [_item("a", "x.py"), _item("b", "x.py"), _item("c", "y.py"), _item("d", "z.py"),
                  _item("e", "w.py")]
        picked = slots.pick(queued, 3)
        assert [(item.fix_id, slot) for item, slot in picked] == [("a", 0), ("c", 1), ("d", 2)]
        done = asyncio.Event()

        async def wait(item: FixItem) -> FixItem:
            _ = await done.wait()
            return item

        for item, slot in picked:
            slots.hold(item, slot, asyncio.create_task(wait(item)))
        assert slots.pick(queued[1:], 3) == []
        slots.free("a")
        again = slots.pick([queued[1], queued[4]], 3)
        assert [(item.fix_id, slot) for item, slot in again] == [("b", 0)]
        assert len(slots.of_batch("b")) == 2 and slots.of_batch("other") == []
        done.set()
        _ = await asyncio.gather(*slots.tasks.values())

    asyncio.run(body())


def test_agents_wait_for_a_slot_and_a_grown_limit_applies() -> None:
    async def body() -> None:
        limit = [1]
        models = FixModelSlots(lambda: limit[0])
        seen: list[int] = []
        most = [0]

        async def agent() -> None:
            async with models.slot() as number:
                seen.append(number)
                most[0] = max(most[0], models.busy)
                await asyncio.sleep(0.05)

        first = asyncio.gather(agent(), agent())
        await asyncio.sleep(0.01)
        assert models.busy == 1
        await first
        assert most[0] == 1 and seen == [0, 0]
        limit[0] = 3
        most[0] = 0
        _ = await asyncio.gather(agent(), agent(), agent())
        assert most[0] == 3

    asyncio.run(body())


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
                             lambda: None, lambda _: None, model_limit=lambda: 3)
        worker = _Worker(fixes.steps)
        fixes._worker = worker  # pyright: ignore[reportAttributeAccessIssue, reportPrivateUsage]
        targets = tuple(_item(f"f{index}", f"m{index}.py").target for index in range(6))
        batch, added, _ = fixes.add(targets, "model", "", "")
        assert added == 6
        async with asyncio.timeout(10):
            while any(item.state in ("queued", "running") for item in fixes.batch_items(batch)):
                await asyncio.sleep(0.01)
        assert worker.most == 6 and worker.slots == set(range(6))  # 3 agents + 4 beside
        await fixes.close()

    asyncio.run(body())


def test_an_agent_at_work_holds_its_cli_busy_in_the_project() -> None:
    async def body() -> None:
        models = FixModelSlots(lambda: 2, "p1")
        async with models.slot("claude"):
            assert held("p1") == {"claude"} and held("p2") == frozenset()
            async with models.slot("claude"):
                assert held("p1") == {"claude"}
            assert held("p1") == {"claude"}
        assert held("p1") == frozenset()
        assert "claude" in refusal("claude")

    asyncio.run(body())


def test_a_running_batch_claims_its_cli_until_it_ends_or_pauses() -> None:
    claim("p1", ("codex", ""))
    assert held("p1") == {"codex"} and held("p2") == frozenset()
    claim("p1", ())
    assert held("p1") == frozenset()


async def _drained(fixes: FindingFixes, batch: str) -> None:
    async with asyncio.timeout(10):
        while any(item.state in ("queued", "running") for item in fixes.batch_items(batch)):
            await asyncio.sleep(0.01)


def test_a_batch_freezes_its_cli_from_start_to_pause(tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_settle(_: object) -> bool:
        return False

    monkeypatch.setattr(fix_checks, "settle", no_settle)

    async def body() -> None:
        fixes = FindingFixes(tmp_path, cast(ProjectAnalysis, object()),
                             cast(ExtensionServices, object()), tmp_path / "fixes",
                             lambda: None, lambda _: None, model_limit=lambda: 1, project="pf")
        fixes._worker = _Worker(fixes.steps)  # pyright: ignore[reportAttributeAccessIssue, reportPrivateUsage]
        targets = tuple(_item(f"f{index}", f"m{index}.py").target for index in range(3))
        batch, _, _ = fixes.add(targets, "model", "claude", "")
        assert held("pf") == {"claude"} and fixes.batches().busy_profiles == ("claude",)
        fixes.control("pause", batch)  # Nothing at work yet: the CLI is free at once.
        assert held("pf") == frozenset() and fixes.batches().busy_profiles == ()
        fixes.control("resume", batch)
        assert held("pf") == {"claude"}
        await _drained(fixes, batch)
        assert held("pf") == frozenset()
        await fixes.close()
        assert held("pf") == frozenset()

    asyncio.run(body())
