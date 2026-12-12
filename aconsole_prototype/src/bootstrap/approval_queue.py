"""The requests that wait for a person, and the log of every decision.

``settle`` is the only way out of the queue. It closes a card once: whoever
comes second (a timeout, another tab, a new rule) learns that it was too late.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections import deque
from collections.abc import Callable
from typing import final

from bootstrap.approval_card_dto import (
    AgentLaunch,
    ApprovalCard,
    Decision,
    DecisionEntry,
    Deliver,
)
from domain.policies.approval_dto import ToolRequest, Verdict
from domain.policies.approval_enums import RiskLevel
from domain.policies.approval_policy import suggest_pattern


@final
class ApprovalQueue:
    def __init__(self) -> None:
        self.cards: dict[str, ApprovalCard] = {}
        """Open requests, oldest first."""
        self.log: deque[DecisionEntry] = deque(maxlen=300)
        self.notify: Callable[[str], object] = lambda _project_id: None

    async def ask(self, launch: AgentLaunch, request: ToolRequest, verdict: Verdict, phase: str, *,
                  native: bool, timeout_s: int, on_timeout: str, deliver: Deliver | None,
                  ) -> Decision:
        now = int(time.time() * 1000)
        card = ApprovalCard(
            id=secrets.token_hex(8), launch=launch, request=request, phase=phase,
            reason=verdict.reason or "No rule covers this action", level=verdict.level,
            suggestion=suggest_pattern(request, launch.root), created_ms=now,
            expires_ms=now + timeout_s * 1000, native=native,
            on_timeout="none" if native and on_timeout == "native" else "deny",
            future=asyncio.get_running_loop().create_future(), deliver=deliver,
        )
        self.cards[card.id] = card
        _ = self.notify(launch.project_id)
        try:
            return await asyncio.wait_for(asyncio.shield(card.future), timeout_s)
        except TimeoutError:
            if not card.answering:
                _ = self.settle(card, (card.on_timeout, f"No answer in {timeout_s} s"), "timeout")
            return await card.future
        except asyncio.CancelledError:
            card.gone = True
            if not card.answering:
                _ = self.settle(card, ("none", "The agent stopped waiting"), "terminal")
            raise

    def settle(self, card: ApprovalCard, decision: Decision, by: str) -> bool:
        if card.future.done():
            return False
        _ = self.cards.pop(card.id, None)
        _ = self.record(card.launch, card.request, decision, by, card.level)
        card.future.set_result(decision)
        _ = self.notify(card.launch.project_id)
        return True

    async def answer(self, card: ApprovalCard, decision: str) -> bool:
        """Give a person's answer to the CLI. False: not confirmed, the card stays open."""
        if card.deliver is not None and decision != "none":
            card.answering = True
            try:
                confirmed = await card.deliver(decision)
            finally:
                card.answering = False
            if not confirmed:
                if card.gone:
                    _ = self.settle(card, ("none", "The agent stopped waiting"), "terminal")
                elif card.expires_ms <= int(time.time() * 1000):
                    late = (card.on_timeout, "No confirmed answer in time")
                    _ = self.settle(card, late, "timeout")
                return False
        reason = "Denied in AConsole" if decision == "deny" else ""
        return self.settle(card, (decision, reason), "person")

    def record(self, launch: AgentLaunch, request: ToolRequest, decision: Decision, by: str,
               level: RiskLevel | None) -> Decision:
        self.log.appendleft(DecisionEntry(
            int(time.time() * 1000), launch.agent, launch.session_id, request.summary,
            decision[0], by, decision[1], level))
        return decision
