"""The modes with a default answer: allow, deny, or by risk level.

Only rules a person saved count here; the presets of the older modes do not.
``allow`` never asks on its own: a person chose it to work without questions, so
only a saved Ask rule, a saved Deny rule or a built-in refusal stops an action.
In the other modes a built-in question goes to a person even over an Allow rule.
"""

from __future__ import annotations

from domain.policies.approval_dto import ApprovalSettings, Verdict
from domain.policies.approval_enums import ApprovalMode, Effect, RiskLevel
from domain.policies.approval_risk import Assessment

DEFAULT_MODES = frozenset((ApprovalMode.ALLOW, ApprovalMode.DENY, ApprovalMode.RISK))
_RANK = {RiskLevel.LOW: 0, RiskLevel.MEDIUM: 1, RiskLevel.HIGH: 2}


def highest(grades: tuple[Assessment, ...]) -> Assessment:
    """The grade that decides: unknown beats known, then the higher level."""
    return max(grades, key=lambda grade: (not grade.known, _RANK[grade.level]))


def decide_by_default(rules: tuple[Verdict | None, ...], grades: tuple[Assessment, ...],
                      whole: Assessment, guarded: Verdict, settings: ApprovalSettings) -> Verdict:
    """``rules[i]`` is the saved rule for part ``i``, graded by ``grades[i]``."""
    for effect in (Effect.DENY, Effect.ASK):
        for rule in rules:
            if rule is not None and rule.effect is effect:
                return rule
    open_parts = tuple(grade for rule, grade in zip(rules, grades, strict=True) if rule is None)
    allowed = next((rule for rule in rules if rule is not None), None)
    if settings.mode is ApprovalMode.ALLOW:
        return allowed if not open_parts and allowed is not None \
            else Verdict(Effect.ALLOW, "Allowed by default", "mode")
    if not open_parts and allowed is not None:
        if guarded.effect is Effect.ASK:
            return guarded
        return allowed if whole.known else Verdict(Effect.ASK, whole.reason, "risk")
    if settings.mode is ApprovalMode.DENY:
        return Verdict(Effect.DENY, "No AConsole rule allows this action", "mode")
    if guarded.effect is Effect.ASK:
        return guarded
    worst = highest((whole, *open_parts))
    if worst.known and _RANK[worst.level] <= _RANK[settings.risk_threshold]:
        return Verdict(Effect.ALLOW, worst.reason, "risk")
    return Verdict(Effect.ASK, worst.reason, "risk")
