"""Every way a delivery can end gives a request whose time is over a final outcome."""

from __future__ import annotations

import asyncio
from typing import final

import pytest

from bootstrap import approval_queue
from bootstrap.approval_card_dto import AgentLaunch, ApprovalCard, Decision
from bootstrap.approval_queue import ApprovalQueue
from domain.policies.approval_dto import ToolRequest, Verdict
from domain.policies.approval_enums import ActionKind

pytestmark = pytest.mark.thread_unsafe


@final
class _Case:
    """One native request; the adapter waits for ``release`` and then ends by ``ending``."""

    def __init__(self, ending: str, timeout_s: int) -> None:
        self.queue = ApprovalQueue()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.ending = ending
        self.asked: asyncio.Task[Decision] = asyncio.create_task(self.queue.ask(
            AgentLaunch("t", "prj", "s1", "opencode", "/p"),
            ToolRequest("opencode", "bash", ActionKind.SHELL, command="make"), Verdict(None),
            "permission", native=True, timeout_s=timeout_s, on_timeout="native",
            deliver=self._deliver))

    async def _deliver(self, _decision: str) -> bool:
        self.started.set()
        _ = await self.release.wait()
        if self.ending == "raises":
            raise RuntimeError("the adapter broke")
        return self.ending == "confirmed"

    async def answer(self) -> tuple[ApprovalCard, asyncio.Task[bool]]:
        await asyncio.sleep(0)
        (card,) = self.queue.cards.values()
        task = asyncio.create_task(self.queue.answer(card, "allow"))
        _ = await self.started.wait()
        return card, task


@pytest.mark.parametrize("ending", ["raises", "refused", "cancelled", "hangs", "confirmed"])
def test_deadline_during_delivery_still_ends_the_request(
    ending: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        if ending == "hangs":
            monkeypatch.setattr(approval_queue, "_DELIVERY_S", 1.5)
        case = _Case(ending, timeout_s=1)
        card, answering = await case.answer()
        async with asyncio.timeout(10):
            while not card.overdue:
                await asyncio.sleep(0.01)
            assert not case.asked.done()
            if ending == "cancelled":
                _ = answering.cancel()
            elif ending != "hangs":
                case.release.set()
            decision = await case.asked
            results = await asyncio.gather(answering, return_exceptions=True)
        confirmed = ending == "confirmed"
        assert decision[0] == ("allow" if confirmed else "none")
        assert [entry.by for entry in case.queue.log] == ["person" if confirmed else "timeout"]
        assert not case.queue.cards
        if ending == "cancelled":
            assert isinstance(results[0], asyncio.CancelledError)
        else:
            assert results == [confirmed]

    asyncio.run(scenario())


@pytest.mark.parametrize("ending", ["raises", "cancelled"])
def test_failed_delivery_before_the_deadline_allows_another_try(ending: str) -> None:
    async def scenario() -> None:
        case = _Case(ending, timeout_s=60)
        card, answering = await case.answer()
        if ending == "cancelled":
            _ = answering.cancel()
        case.release.set()
        _ = await asyncio.gather(answering, return_exceptions=True)
        assert card.id in case.queue.cards and not card.answering
        case.ending = "confirmed"
        assert await case.queue.answer(card, "allow")
        assert (await case.asked)[0] == "allow"

    asyncio.run(scenario())


def test_agent_that_leaves_while_its_answer_fails_closes_the_request() -> None:
    async def scenario() -> None:
        case = _Case("raises", timeout_s=1)
        card, answering = await case.answer()
        while not card.overdue:
            await asyncio.sleep(0.01)
        _ = case.asked.cancel()
        _ = await asyncio.gather(case.asked, return_exceptions=True)
        assert card.gone
        case.release.set()
        assert not await answering
        assert not case.queue.cards
        assert case.queue.log[0].by == "terminal"

    asyncio.run(scenario())
