"""Answer CLI permission requests by policy, or by a person through a browser card.

``decide`` is the single decision point for every CLI: hooks of Claude Code and
Codex reach it over loopback HTTP, OpenCode requests through a watcher. Phase
``pre`` runs before every tool call and never waits; phase ``permission`` runs
when the CLI would ask its own question and may open a card.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections import deque
from collections.abc import Callable
from typing import final

from bootstrap.approval_card_dto import AgentLaunch, ApprovalCard, DecisionEntry
from bootstrap.settings_lease import SettingsLease
from core.tools.json_text_parser import JsonValue
from domain.policies.approval_dto import ApprovalRule, RequestContext, ToolRequest
from domain.policies.approval_enums import ApprovalMode, Effect
from domain.policies.approval_policy import evaluate, suggest_pattern
from infrastructure.persistence.approval_config_store import load_rules, load_settings

type Decision = tuple[str, str]
_NONE: Decision = ("none", "")


@final
class BrowserApprovals:
    def __init__(self, settings: SettingsLease) -> None:
        self.lease = settings
        self.settings = load_settings(settings.connection)
        self.rules: tuple[ApprovalRule, ...] = load_rules(settings.connection)
        self.launches: dict[str, AgentLaunch] = {}
        self.cards: dict[str, ApprovalCard] = {}
        self.log: deque[DecisionEntry] = deque(maxlen=300)
        self.port: Callable[[], int | None] = lambda: None

    @property
    def url(self) -> str:
        port = self.port()
        return f"http://127.0.0.1:{port}/hooks/approval" if port else ""

    def register(self, project_id: str, session_id: str, agent: str, root: str) -> AgentLaunch:
        launch = AgentLaunch(secrets.token_urlsafe(24), project_id, session_id, agent, root)
        self.launches[launch.token] = launch
        return launch

    def forget(self, launch: AgentLaunch) -> None:
        _ = self.launches.pop(launch.token, None)
        for card in tuple(self.cards.values()):
            if card.launch is launch:
                self.close_card(card, "none")

    async def hook(self, token: str, document: dict[str, JsonValue]) -> dict[str, str]:
        from infrastructure.agents.approval_request_reader import from_hook

        launch = self.launches.get(token)
        payload = document.get("payload")
        phase = document.get("phase")
        if launch is None or not isinstance(payload, dict) or phase not in ("pre", "permission"):
            return {"decision": "none"}
        request = from_hook(launch.agent, payload, launch.root)
        decision, reason = await self.decide(launch, request, str(phase))
        return {"decision": decision, "reason": reason}

    async def decide(self, launch: AgentLaunch, request: ToolRequest, phase: str) -> Decision:
        settings = self.settings
        if not settings.covers(launch.agent):
            return _NONE
        context = RequestContext(launch.root, launch.project_id, launch.session_id)
        verdict = evaluate(request, context, settings, self.rules)
        if verdict.effect is Effect.DENY:
            return self._logged(launch, request, ("deny", verdict.reason), verdict.source)
        if verdict.effect is Effect.ALLOW:
            if phase == "pre" and launch.agent == "codex":
                return _NONE
            return self._logged(launch, request, ("allow", verdict.reason), verdict.source)
        if phase == "pre":
            ask = verdict.effect is Effect.ASK and launch.agent == "claude"
            return ("ask", verdict.reason) if ask else _NONE
        if settings.mode is ApprovalMode.AUTONOMOUS:
            reason = verdict.reason or "No AConsole rule allows this action"
            return self._logged(launch, request, ("deny", f"{reason}; running unattended"),
                                "mode")
        return await self._ask_person(launch, request, verdict.reason)

    async def _ask_person(self, launch: AgentLaunch, request: ToolRequest, why: str,
                          ) -> Decision:
        now = int(time.time() * 1000)
        timeout_s = max(10, min(self.settings.timeout_s, 840))
        card = ApprovalCard(
            id=secrets.token_hex(8), launch=launch, request=request,
            reason=why, suggestion=suggest_pattern(request, launch.root), created_ms=now,
            expires_ms=now + timeout_s * 1000,
            future=asyncio.get_running_loop().create_future(),
        )
        self.cards[card.id] = card
        try:
            answer = await asyncio.wait_for(asyncio.shield(card.future), timeout_s)
        except TimeoutError:
            answer = "deny" if self.settings.on_timeout == "deny" else "none"
            self.close_card(card, answer)
            reason = f"No answer in {timeout_s} s"
            return self._logged(launch, request, (answer, reason), "timeout")
        except asyncio.CancelledError:
            _ = self._logged(launch, request, ("none", "Answered in the terminal"), "terminal")
            raise
        finally:
            _ = self.cards.pop(card.id, None)
        return (answer, "Denied in AConsole" if answer == "deny" else "")

    def close_card(self, card: ApprovalCard, answer: str) -> None:
        _ = self.cards.pop(card.id, None)
        if not card.future.done():
            card.future.set_result(answer)

    def recheck_cards(self) -> None:
        """Settle open cards that a new rule now covers."""
        for card in tuple(self.cards.values()):
            launch = card.launch
            context = RequestContext(launch.root, launch.project_id, launch.session_id)
            verdict = evaluate(card.request, context, self.settings, self.rules)
            if verdict.effect in (Effect.ALLOW, Effect.DENY):
                effect = str(verdict.effect)
                _ = self._logged(launch, card.request, (effect, verdict.reason), verdict.source)
                self.close_card(card, effect)

    def _logged(self, launch: AgentLaunch, request: ToolRequest, decision: Decision,
                by: str) -> Decision:
        self.log.appendleft(DecisionEntry(
            int(time.time() * 1000), launch.agent, launch.session_id, request.summary,
            decision[0], by, decision[1]))
        return decision

    def record(self, card: ApprovalCard, answer: str, by: str) -> None:
        _ = self._logged(card.launch, card.request, (answer, ""), by)
