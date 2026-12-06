"""Apply remembered scoped Allow and Deny before T07 opens a prompt.

A rule belongs to one confirmed session. It narrows the request by tool, risk
tag, and normalized scope. A matched Allow answers the hook directly, a
matched Deny answers it with an explicit refusal, and a miss stays pending so
T07 still owns the 540 s approval. Deny wins only among equally specific
rules; a longer scope prefix is more specific and is considered first.

The same repository is the single deletion path for W22: removal is keyed by
session and rule id, so a foreign session cannot delete another session's
rule and repeating a deletion returns ``False``.
"""

from __future__ import annotations

from typing import final

from application.use_cases.apply_session_approval_rule_dto import (
    ApprovalRule,
    RuleVerdict,
    Scope,
)
from application.use_cases.apply_session_approval_rule_protocol import (
    SessionApprovalRuleRepository,
)
from application.use_cases.apply_session_approval_rule_values import (
    normalized_scope,
    rule_decision,
    rule_matches,
)
from domain.enums.domain_enums import ApprovalDecision


def find_rule(
    session_id: str,
    risk_tag: str,
    scope: Scope,
    rules: tuple[ApprovalRule, ...],
) -> ApprovalRule | None:
    """Return the most specific matching rule, preferring Deny on a tie."""
    best: ApprovalRule | None = None
    best_key: tuple[int, int, int, int] = (-1, -1, -1, -1)
    for rule in rules:
        decision = rule_decision(rule)
        if decision is None:
            continue
        specificity = rule_matches(session_id, risk_tag, scope, rule)
        if specificity is None:
            continue
        deny_rank = 1 if decision is ApprovalDecision.DENY else 0
        key = (*specificity, deny_rank)
        if key > best_key:
            best = rule
            best_key = key
    return best


def match_rule(
    session_id: str,
    risk_tag: str,
    scope: Scope,
    rules: tuple[ApprovalRule, ...],
) -> RuleVerdict:
    """Return Allow, Deny, or Pending for one request and one session."""
    rule = find_rule(session_id, risk_tag, scope, rules)
    if rule is None:
        return RuleVerdict.PENDING
    decision = rule_decision(rule)
    if decision is ApprovalDecision.DENY:
        return RuleVerdict.DENY
    if decision is ApprovalDecision.ALLOW:
        return RuleVerdict.ALLOW
    return RuleVerdict.PENDING


def apply_session_approval_rule(
    session_id: str,
    risk_tag: str,
    scope: Scope,
    rules: tuple[ApprovalRule, ...],
) -> RuleVerdict:
    """Module-level alias used by callers that name the use case explicitly."""
    return match_rule(session_id, risk_tag, scope, rules)


@final
class ApplySessionApprovalRule:
    """Match one request against the rules loaded for its confirmed session."""

    def __init__(self, repository: SessionApprovalRuleRepository) -> None:
        self._repository: SessionApprovalRuleRepository = repository

    def find(self, session_id: str, risk_tag: str, scope: Scope) -> RuleVerdict:
        """Load the session rules and apply the scoped matcher."""
        return match_rule(session_id, risk_tag, scope, self.list_rules(session_id))

    def match(self, session_id: str, risk_tag: str, scope: Scope) -> RuleVerdict:
        """Alias matching the T10 command name."""
        return self.find(session_id, risk_tag, scope)

    def list_rules(self, session_id: str) -> tuple[ApprovalRule, ...]:
        """Return the confirmed session's rules without crossing its boundary."""
        safe_session = _required(session_id, "session_id")
        return self._repository.list_rules(safe_session)

    def remove(self, session_id: str, rule_id: str) -> bool:
        """Remove one rule through the shared W22 repository path."""
        safe_session = _required(session_id, "session_id")
        safe_rule = _required(rule_id, "rule_id")
        return self._repository.remove_rule(safe_session, safe_rule)

    def remove_rule(self, session_id: str, rule_id: str) -> bool:
        """Alias matching the repository method name."""
        return self.remove(session_id, rule_id)

    def delete_rule(self, session_id: str, rule_id: str) -> bool:
        """Compatibility alias for the W22 presenter wording."""
        return self.remove(session_id, rule_id)


def _required(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


ApprovalRules = ApplySessionApprovalRule
SessionApprovalRules = ApplySessionApprovalRule

__all__ = [
    "ApprovalRule",
    "ApprovalRules",
    "ApplySessionApprovalRule",
    "RuleVerdict",
    "Scope",
    "SessionApprovalRuleRepository",
    "SessionApprovalRules",
    "apply_session_approval_rule",
    "find_rule",
    "match_rule",
    "normalized_scope",
]
