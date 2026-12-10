"""Browser commands of the approval feature: cards, settings, rules, log."""

from __future__ import annotations

import secrets
import time
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid as _invalid
from contracts import approval_command_dto as dto
from domain.policies.approval_dto import KNOWN_AGENTS, ApprovalRule, ApprovalSettings
from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect, RuleScope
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

    def pending(self, principal: Principal, _raw: object) -> list[dict[str, object]]:
        return [card.wire() for card in self._service.cards.values()
                if card.launch.project_id == principal.project_id]

    def answer(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalAnswerParams) or raw.decision not in (
                "allow", "deny", "native"):
            raise _invalid("Invalid approval answer.")
        card = self._service.cards.get(raw.approval_id)
        if card is None or card.launch.project_id != principal.project_id:
            raise _invalid("This request is no longer waiting.")
        answer = "none" if raw.decision == "native" else raw.decision
        self._service.record(card, answer, "person")
        self._service.close_card(card, answer)
        if raw.remember and answer != "none":
            scope = _scope(raw.remember)
            self._store_rule(ApprovalRule(
                id=secrets.token_hex(6), effect=Effect(answer), kind=card.request.kind.value,
                pattern=raw.pattern.strip() or card.suggestion, scope=scope,
                project_id=principal.project_id if scope is not RuleScope.GLOBAL else "",
                session_id=card.launch.session_id if scope is RuleScope.SESSION else "",
                created_ms=_now()))
        return {"ok": True}

    def config(self, _principal: Principal, _raw: object) -> dict[str, object]:
        service = self._service
        return {"settings": service.settings, "rules": service.rules,
                "log": [entry.wire() for entry in service.log],
                "guards": GUARD_DESCRIPTIONS, "agents": KNOWN_AGENTS}

    def save_settings(self, _principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalSettingsParams) or raw.on_timeout not in (
                "native", "deny") or raw.mode not in {mode.value for mode in ApprovalMode}:
            raise _invalid("Invalid approval settings.")
        value = ApprovalSettings(
            enabled=raw.enabled, mode=ApprovalMode(raw.mode),
            timeout_s=max(10, min(raw.timeout_s, 840)), on_timeout=raw.on_timeout,
            auto_read=raw.auto_read, auto_edit=raw.auto_edit,
            auto_safe_shell=raw.auto_safe_shell,
            agents={name: bool(raw.agents.get(name, False)) for name in KNOWN_AGENTS})
        with self._service.lease.connection as settings:
            save_settings(settings, value)
        self._service.settings = value
        self._service.recheck_cards()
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

    def delete_rule(self, _principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.ApprovalRuleIdParams):
            raise _invalid("Invalid rule.")
        kept = tuple(rule for rule in self._service.rules if rule.id != raw.rule_id)
        removed = len(kept) != len(self._service.rules)
        if removed:
            with self._service.lease.connection as settings:
                save_rules(settings, kept)
            self._service.rules = kept
        return {"removed": removed}

    def _store_rule(self, rule: ApprovalRule) -> None:
        rules = (*self._service.rules, rule)
        with self._service.lease.connection as settings:
            save_rules(settings, rules)
        self._service.rules = rules
        self._service.recheck_cards()


def _scope(text: str) -> RuleScope:
    try:
        return RuleScope(text)
    except ValueError as error:
        raise _invalid("Unknown rule scope.") from error


def _now() -> int:
    return int(time.time() * 1000)
