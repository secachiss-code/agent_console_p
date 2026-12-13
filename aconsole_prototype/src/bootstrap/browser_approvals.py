"""Answer CLI permission requests by policy, or by a person in the browser.

``decide`` is the single decision point for every CLI: hooks of Claude Code and
Codex reach it over loopback HTTP, OpenCode requests through a watcher. Phase
``pre`` runs before every tool call, phase ``permission`` when the CLI would ask
its own question. The modes with a default answer settle everything in ``pre``,
so the result does not depend on whether the CLI happens to ask. Codex cannot
be told to ask, so there its early hook waits for the person.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import replace
from typing import final

from bootstrap.approval_card_dto import (
    AgentLaunch,
    ApprovalCard,
    Context,
    Coverage,
    Decision,
    Deliver,
    Started,
)
from bootstrap.approval_queue import ApprovalQueue
from bootstrap.settings_lease import SettingsLease
from core.tools.json_text_parser import JsonValue
from domain.policies.approval_dto import ApprovalRule, RequestContext, ToolRequest, Verdict
from domain.policies.approval_enums import ApprovalMode, Effect
from domain.policies.approval_modes import DEFAULT_MODES
from domain.policies.approval_policy import evaluate
from infrastructure.agents.approval_request_reader import from_hook
from infrastructure.persistence.approval_config_store import load_rules, load_settings

_NONE: Decision = ("none", "")
_GRANT_S = 60.0


@final
class BrowserApprovals:
    def __init__(self, settings: SettingsLease) -> None:
        self.lease = settings
        self.settings = load_settings(settings.connection)
        self.rules: tuple[ApprovalRule, ...] = load_rules(settings.connection)
        self.launches: dict[str, AgentLaunch] = {}
        self.coverage: dict[tuple[str, str], Coverage] = {}
        self.queue = ApprovalQueue()
        self.port: Callable[[], int | None] = lambda: None
        self._grants: dict[tuple[str, ToolRequest], float] = {}

    @property
    def url(self) -> str:
        port = self.port()
        return f"http://127.0.0.1:{port}/hooks/approval" if port else ""

    @property
    def strict(self) -> bool:
        return self.settings.mode in DEFAULT_MODES

    def register(self, project_id: str, session_id: str, agent: str, root: str,
                 started: Started | None = None, context: Context | None = None) -> AgentLaunch:
        launch = AgentLaunch(secrets.token_urlsafe(24), project_id, session_id, agent, root,
                             started, context)
        self.launches[launch.token] = launch
        self.cover(project_id, session_id, agent, "active")
        return launch

    def cover(self, project_id: str, session_id: str, agent: str, state: str,
              detail: str = "") -> None:
        fresh = Coverage(project_id, session_id, agent, state, detail)
        if self.coverage.get((project_id, session_id)) != fresh:
            self.coverage[project_id, session_id] = fresh
            _ = self.queue.notify(project_id)

    def forget(self, launch: AgentLaunch) -> None:
        """The CLI is gone: release its requests. An early hook must not run the tool."""
        if self.launches.pop(launch.token, None) is None:
            return
        for card in tuple(self.queue.cards.values()):
            if card.launch is launch:
                answer = "none" if card.native else "deny"
                _ = self.queue.settle(card, (answer, "The agent was stopped"), "stopped")
        self._grants = {key: end for key, end in self._grants.items() if key[0] != launch.token}

    async def hook(self, token: str, document: dict[str, JsonValue]) -> dict[str, str]:
        launch = self.launches.get(token)
        payload = document.get("payload")
        phase = document.get("phase")
        if launch is not None and isinstance(payload, dict) and phase == "session":
            ident, path = payload.get("session_id"), payload.get("transcript_path")
            if launch.started is not None and isinstance(ident, str) and ident:
                await launch.started(ident, path if isinstance(path, str) else None)
            return {}
        if launch is not None and phase == "prompt":
            return {"context": await launch.context()} if launch.context is not None else {}
        if launch is None or not isinstance(payload, dict) or phase not in ("pre", "permission"):
            return {"decision": "none"}
        request = from_hook(launch.agent, payload, launch.root)
        decision, reason = await self.decide(launch, request, str(phase))
        if decision == "allow" and phase == "pre" and launch.agent == "codex":
            # Codex has no early "allow": silence lets the call go on.
            return {"decision": "none"}
        return {"decision": decision, "reason": reason}

    async def decide(self, launch: AgentLaunch, request: ToolRequest, phase: str,
                     deliver: Deliver | None = None) -> Decision:
        outcome = self._outcome(launch, request, phase)
        if not isinstance(outcome, Verdict):
            decision, by, verdict = outcome
            if by:
                _ = self.queue.record(launch, request, decision, by, verdict.level)
            return decision
        native = phase == "permission"
        key = (launch.token, replace(request, tool=""))
        if native and self._grants.pop(key, 0.0) > time.monotonic():
            return self.queue.record(launch, request, ("allow", "Allowed a moment ago"),
                                     "person", outcome.level)
        answer = await self.queue.ask(
            launch, request, outcome, phase, native=native, deliver=deliver,
            timeout_s=max(10, min(self.settings.timeout_s, 840)),
            on_timeout=self.settings.on_timeout)
        if not native and answer[0] == "allow":
            self._grants[key] = time.monotonic() + _GRANT_S
        return answer

    def _outcome(self, launch: AgentLaunch, request: ToolRequest, phase: str,
                 ) -> Verdict | tuple[Decision, str, Verdict]:
        """A final answer with its source (empty: not logged), or a verdict for a person."""
        settings = self.settings
        if not settings.covers(launch.agent):
            return _NONE, "", Verdict(None)
        context = RequestContext(launch.root, launch.project_id, launch.session_id)
        verdict = evaluate(request, context, settings, self.rules)
        pre, codex = phase == "pre", launch.agent == "codex"
        if pre and self.strict and request.internal and not verdict.source.startswith("rule:"):
            return _NONE, "", verdict
        if request.question and settings.mode in (ApprovalMode.ALLOW, ApprovalMode.RISK) \
                and not verdict.source.startswith("rule:"):
            # Allowing it here would return an empty answer instead of the person's.
            return _NONE, "", verdict
        # Only a launch that AConsole gave its methods to: the name alone proves nothing.
        if request.own and launch.context is not None and not verdict.source.startswith("rule:"):
            return ("allow", "Reads the AConsole project state"), "", verdict
        if verdict.effect is Effect.DENY:
            return ("deny", verdict.reason), verdict.source, verdict
        if verdict.effect is Effect.ALLOW:
            if pre and codex and not self.strict:
                return _NONE, "", verdict
            return ("allow", verdict.reason), verdict.source, verdict
        if pre and self.strict and codex:
            return verdict
        if pre:
            ask = verdict.effect is Effect.ASK and launch.agent == "claude"
            return (("ask", verdict.reason) if ask else _NONE), "", verdict
        if settings.mode is ApprovalMode.AUTONOMOUS:
            reason = verdict.reason or "No AConsole rule allows this action"
            return ("deny", f"{reason}; running unattended"), "mode", verdict
        return verdict

    def recheck(self, skip: ApprovalCard | None = None) -> None:
        """Put every open request through the policy again after a change of rules or mode."""
        for card in tuple(self.queue.cards.values()):
            if card is skip or card.answering:
                continue
            outcome = self._outcome(card.launch, card.request, card.phase)
            if isinstance(outcome, Verdict):
                card.reason = outcome.reason or card.reason
                card.level = outcome.level
            else:
                _ = self.queue.settle(card, outcome[0], outcome[1] or "settings")
        for project in {launch.project_id for launch in self.launches.values()}:
            _ = self.queue.notify(project)
