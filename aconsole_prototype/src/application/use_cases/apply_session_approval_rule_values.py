"""Scope normalization and rule filtering for T10.

Path scopes reuse the existing :class:`ScopePolicy` component parser, so a
rule for ``src/app`` never matches the neighbouring ``src/application``.
Command scopes are tokenized before the same component comparison, which keeps
the remembered prefix on whole tokens rather than on raw text.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from typing import TypeGuard

from application.use_cases.apply_session_approval_rule_dto import ApprovalRule, Scope
from domain.enums.domain_enums import ApprovalDecision
from domain.policies.scope_policy import ScopePolicy


def normalized_scope(scope: Scope) -> tuple[tuple[str, ...], ...]:
    """Normalize every requested scope with the shared component parser."""
    if not scope.paths:
        return ((),)
    return tuple(_components(path) for path in scope.paths)


def rule_scope(rule: ApprovalRule) -> tuple[tuple[str, ...], ...]:
    """Normalize the stored scope of one rule; an empty scope is a wildcard."""
    raw = getattr(rule, "effective_scope", None)
    if raw is None:
        raw = getattr(rule, "scope", None)
    if raw is None:
        raw = getattr(rule, "command_prefix", "")
    if isinstance(raw, str):
        return ((),) if not raw.strip() else (_components(raw),)
    if isinstance(raw, Sequence):
        values = tuple(item for item in raw if isinstance(item, str) and item.strip())
        return ((),) if not values else tuple(_components(item) for item in values)
    return ((),)


def rule_matches(
    session_id: str,
    risk_tag: str,
    scope: Scope,
    rule: ApprovalRule,
) -> tuple[int, int, int] | None:
    """Return the specificity key of one matching rule, or ``None`` on a miss."""
    if not _session_matches(session_id, rule):
        return None
    if not _risk_matches(risk_tag, rule):
        return None
    if not _tool_matches(scope.tool_name, rule):
        return None
    requested = normalized_scope(scope)
    specificity = _scope_specificity(requested, rule_scope(rule))
    if specificity is None:
        return None
    risk_specificity = 1 if _risk_values(rule) else 0
    tool_specificity = 1 if _rule_tool(rule) else 0
    return (specificity, risk_specificity, tool_specificity)


def rule_decision(rule: ApprovalRule) -> ApprovalDecision | None:
    """Return Allow or Deny for a rule, ignoring any other stored value."""
    raw: object = getattr(rule, "behavior", None)
    if raw is None:
        raw = getattr(rule, "decision", None)
    if isinstance(raw, ApprovalDecision):
        return raw if raw in (ApprovalDecision.ALLOW, ApprovalDecision.DENY) else None
    if isinstance(raw, str):
        try:
            parsed = ApprovalDecision(raw)
        except ValueError:
            return None
        return parsed if parsed in (ApprovalDecision.ALLOW, ApprovalDecision.DENY) else None
    return None


def _components(text: str) -> tuple[str, ...]:
    stripped = text.strip()
    if not stripped:
        return ()
    if any(character.isspace() for character in stripped) and "/" not in stripped:
        try:
            parts: list[str] = list(shlex.split(stripped))
        except ValueError:
            parts = stripped.split()
    else:
        parts = list(ScopePolicy.normalize_prefix(stripped))
    while parts and parts[-1] in {"*", "**"}:
        _ = parts.pop()
    return tuple(part for part in parts if part not in {"", "."})


def _scope_specificity(
    requested: tuple[tuple[str, ...], ...],
    stored: tuple[tuple[str, ...], ...],
) -> int | None:
    best: int | None = None
    for rule_path in stored:
        for request_path in requested:
            if rule_path == request_path[: len(rule_path)]:
                length = len(rule_path)
                best = length if best is None else max(best, length)
    return best


def _session_matches(session_id: str, rule: ApprovalRule) -> bool:
    raw: object = getattr(rule, "effective_session", None)
    if raw is None:
        raw = getattr(rule, "session_id", None) or getattr(rule, "tab_id", None)
    return isinstance(raw, str) and bool(raw) and raw == session_id


def _risk_values(rule: ApprovalRule) -> tuple[str, ...]:
    raw: object = getattr(rule, "risk_values", None)
    if _is_text_tuple(raw):
        return tuple(item for item in raw if item)
    values: list[str] = []
    single: object = getattr(rule, "risk_tag", "")
    if isinstance(single, str) and single:
        values.append(single)
    many: object = getattr(rule, "risk_tags", ())
    if _is_text_tuple(many):
        values.extend(item for item in many if item)
    return tuple(dict.fromkeys(values))


def _is_text_tuple(value: object) -> TypeGuard[tuple[str, ...]]:
    if not isinstance(value, tuple):
        return False
    return all(isinstance(item, str) for item in value)  # pyright: ignore[reportUnknownVariableType]


def _risk_matches(risk_tag: str, rule: ApprovalRule) -> bool:
    stored = _risk_values(rule)
    return not stored or risk_tag in stored


def _rule_tool(rule: ApprovalRule) -> str:
    raw: object = getattr(rule, "tool_name", "")
    return raw if isinstance(raw, str) else ""


def _tool_matches(requested: str, rule: ApprovalRule) -> bool:
    stored = _rule_tool(rule)
    return not stored or not requested or stored == requested


__all__ = [
    "normalized_scope",
    "rule_decision",
    "rule_matches",
    "rule_scope",
]
