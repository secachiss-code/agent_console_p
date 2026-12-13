"""Browser commands of the approval feature: cards, settings, rules, log."""

from __future__ import annotations

import secrets
import sqlite3
import time
from dataclasses import replace
from typing import final

import sqlcipher3

from application.use_cases.read_app_snapshot import Principal
from bootstrap.approval_card_dto import ApprovalCard
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid as _invalid
from contracts import approval_command_dto as dto
from domain.policies.approval_dto import KNOWN_AGENTS, ApprovalRule, ApprovalSettings
from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect, RiskLevel, RuleScope
from domain.policies.approval_guards import GUARD_DESCRIPTIONS
from infrastructure.persistence.approval_config_store import save_rules, save_settings
from presentation.transport.rpc_router import RpcRouter

_KINDS = {"", *(kind.value for kind in ActionKind)}


@final
class ApprovalRpc:
    def __init__(self, service: BrowserApprovals) -> None:
        self._service = service

    def register(self, router: RpcRouter) -> None:
        router.register("approval.pending", None, self.pending)
        router.register("approval.answer", dto.ApprovalAnswerParams, self.answer)
        router.register("approval.config", None, self.config)
        router.register("approval.saveSettings", dto.ApprovalSettingsParams, self.save_settings)
        router.register("approval.addRule", dto.ApprovalRuleParams, self.add_rule)
        router.register("approval.deleteRule", dto.ApprovalRuleIdParams, self.delete_rule)

    def pending(self, principal: Principal, _raw: object) -> dict[str, object]:
        """Open requests, oldest first, and how well each session's CLI is covered."""
        service, project = self._service, principal.project_id
        return {
            "requests": [card.wire() for card in service.queue.cards.values()
                         if card.launch.project_id == project],
            "coverage": [
                {"session_id": item.session_id, "agent": item.agent, "detail": item.detail,
                 "state": item.state if item.state == "unavailable"
                 or service.settings.covers(item.agent) else "off"}
                for item in service.coverage.values() if item.project_id == project],
        }

    async def answer(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalAnswerParams) or raw.decision not in (
                "allow", "deny", "native"):
            raise _invalid("Invalid approval answer.")
        card = self._service.queue.cards.get(raw.approval_id)
        if card is None or card.launch.project_id != principal.project_id:
            raise _invalid("This request is no longer waiting.")
        if card.answering:
            raise _invalid("This request is already being answered.")
        if raw.decision == "native" and not card.native:
            raise _invalid("This agent would not ask in its terminal. Allow or deny here.")
        answer = "none" if raw.decision == "native" else raw.decision
        # The rule is saved first: a failure leaves the request open for another try.
        if raw.remember and answer != "none":
            scope = _scope(raw.remember)
            self._store_rule(ApprovalRule(
                id=secrets.token_hex(6), effect=Effect(answer), kind=card.request.kind.value,
                pattern=raw.pattern.strip() or card.suggestion, scope=scope,
                project_id=principal.project_id if scope is not RuleScope.GLOBAL else "",
                session_id=card.launch.session_id if scope is RuleScope.SESSION else "",
                created_ms=_now()), skip=card)
        if not await self._service.queue.answer(card, answer):
            raise _invalid("The agent did not confirm the answer." + (
                " Try again." if card.id in self._service.queue.cards else
                " It is no longer waiting."))
        return {"ok": True}

    def config(self, principal: Principal, _raw: object) -> dict[str, object]:
        service = self._service
        project = principal.project_id
        return {"settings": service.settings,
                "rules": [rule for rule in service.rules if rule.project_id in ("", project)],
                "log": [entry.wire() for entry in service.queue.log
                        if entry.project_id == project],
                "guards": GUARD_DESCRIPTIONS, "agents": KNOWN_AGENTS}

    def save_settings(self, _principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalSettingsParams) or raw.on_timeout not in (
                "native", "deny") or raw.mode not in {mode.value for mode in ApprovalMode} or (
                raw.risk_threshold not in (RiskLevel.LOW, RiskLevel.MEDIUM)):
            raise _invalid("Invalid approval settings.")
        value = ApprovalSettings(
            enabled=raw.enabled, mode=ApprovalMode(raw.mode),
            timeout_s=max(10, min(raw.timeout_s, 840)), on_timeout=raw.on_timeout,
            auto_read=raw.auto_read, auto_edit=raw.auto_edit,
            auto_safe_shell=raw.auto_safe_shell,
            agents={name: bool(raw.agents.get(name, False)) for name in KNOWN_AGENTS},
            risk_threshold=RiskLevel(raw.risk_threshold))
        with self._service.lease.connection as settings:
            save_settings(settings, value)
        self._service.settings = value
        self._service.recheck()
        return {"settings": value}

    def add_rule(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalRuleParams) or raw.effect not in (
                "allow", "deny", "ask") or raw.kind not in _KINDS:
            raise _invalid("Invalid rule.")
        scope = _scope(raw.scope)
        if scope is RuleScope.SESSION and not raw.session_id:
            raise _invalid("A session rule needs a session.")
        rule = ApprovalRule(
            id=secrets.token_hex(6), effect=Effect(raw.effect), kind=raw.kind,
            pattern=raw.pattern.strip(), agent=raw.agent if raw.agent in KNOWN_AGENTS else "",
            scope=scope,
            project_id=principal.project_id if scope is not RuleScope.GLOBAL else "",
            session_id=raw.session_id if scope is RuleScope.SESSION else "", created_ms=_now())
        self._store_rule(rule)
        return {"rule": rule}

    def delete_rule(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalRuleIdParams):
            raise _invalid("Invalid rule.")
        kept = tuple(rule for rule in self._service.rules if rule.id != raw.rule_id
                     or rule.project_id not in ("", principal.project_id))
        removed = len(kept) != len(self._service.rules)
        if removed:
            with self._service.lease.connection as settings:
                save_rules(settings, kept)
            self._service.rules = kept
            self._service.recheck()
        return {"removed": removed}

    def _store_rule(self, rule: ApprovalRule, skip: ApprovalCard | None = None) -> None:
        known = self._service.rules
        if any(replace(old, id=rule.id, created_ms=rule.created_ms) == rule for old in known):
            return
        rules = (*known, rule)
        try:
            with self._service.lease.connection as settings:
                save_rules(settings, rules)
        except (sqlite3.Error, sqlcipher3.Error) as error:
            raise _invalid(f"Could not save the rule: {error}") from error
        self._service.rules = rules
        self._service.recheck(skip)


def _scope(text: str) -> RuleScope:
    try:
        return RuleScope(text)
    except ValueError as error:
        raise _invalid("Unknown rule scope.") from error


def _now() -> int:
    return int(time.time() * 1000)
