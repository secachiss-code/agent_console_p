"""Decide one agent tool call: guards first, then rules and presets, then the mode.

The result is ``allow``, ``deny``, ``ask`` (a person must decide) or no
opinion (``effect is None``): the CLI then follows its own permission flow.
"""

from __future__ import annotations

import posixpath

from domain.policies.approval_dto import (
    ApprovalRule,
    ApprovalSettings,
    RequestContext,
    ToolRequest,
    Verdict,
)
from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect
from domain.policies.approval_guards import guard
from domain.policies.approval_paths import absolute, relative
from domain.policies.approval_rules import (
    applicable,
    match_path,
    match_segment,
    match_tool,
    preset_path,
    safe_segment,
    suggest_segment,
)
from domain.policies.shell_plan import parse_shell

_RANK = {Effect.ALLOW: 0, Effect.ASK: 1, Effect.DENY: 2}


def evaluate(request: ToolRequest, context: RequestContext, settings: ApprovalSettings,
             rules: tuple[ApprovalRule, ...]) -> Verdict:
    plan = parse_shell(request.command) if request.kind is ActionKind.SHELL else None
    guarded = guard(request, plan, context.root)
    if guarded.effect is Effect.DENY:
        return guarded
    mine = applicable(rules, request.agent, context)
    parts: list[Verdict] = []
    if request.kind is ActionKind.SHELL:
        if plan is not None:
            for segment in plan.segments:
                parts.append(_from_rule(match_segment(segment, mine), " ".join(segment))
                             or _preset(settings.auto_safe_shell and safe_segment(segment),
                                        "read-only command"))
            for target in plan.writes:
                path = absolute(target, context.root)
                parts.append(_path_verdict(path, ActionKind.EDIT, mine, settings, context))
    elif request.kind in (ActionKind.EDIT, ActionKind.READ) and request.paths:
        parts.extend(_path_verdict(path, request.kind, mine, settings, context)
                     for path in request.paths)
    else:
        text = f"{request.tool} {request.detail}".strip()
        parts.append(_from_rule(match_tool(text, request.kind, mine), request.tool)
                     or Verdict(None))
    combined = _combine(parts)
    if combined.effect is Effect.DENY:
        return combined
    if guarded.effect is Effect.ASK:
        return guarded
    if combined.effect is Effect.ALLOW and settings.mode is ApprovalMode.MANUAL:
        return Verdict(None, "Manual mode", "mode")
    return combined


def suggest_pattern(request: ToolRequest, root: str) -> str:
    """The narrowest rule pattern that would cover this request again."""
    if request.kind is ActionKind.SHELL:
        plan = parse_shell(request.command)
        return suggest_segment(plan.segments[0]) if plan is not None else request.command
    if request.kind in (ActionKind.EDIT, ActionKind.READ) and request.paths:
        rel = relative(request.paths[0], root)
        folder = posixpath.dirname(rel)
        return f"{folder}/*" if folder and not folder.startswith("/") else rel
    return request.tool


def _path_verdict(path: str, kind: ActionKind, rules: tuple[ApprovalRule, ...],
                  settings: ApprovalSettings, context: RequestContext) -> Verdict:
    return (_from_rule(match_path(path, kind, rules, context), path)
            or _preset(preset_path(path, kind, settings, context.root),
                       f"{kind.value} inside the project"))


def _from_rule(rule: ApprovalRule | None, what: str) -> Verdict | None:
    if rule is None:
        return None
    pattern = rule.pattern or "*"
    return Verdict(rule.effect, f"{rule.scope.value} rule '{pattern}' for {what}",
                   f"rule:{rule.id}")


def _preset(matched: bool, reason: str) -> Verdict:
    return Verdict(Effect.ALLOW, f"Preset: {reason}", "preset") if matched else Verdict(None)


def _combine(parts: list[Verdict]) -> Verdict:
    """Deny if any part is denied, Ask if any asks, Allow only if every part is allowed."""
    if not parts:
        return Verdict(None)
    worst = max((part for part in parts if part.effect is not None),
                key=lambda part: _RANK[part.effect] if part.effect else -1, default=None)
    if worst is not None and worst.effect in (Effect.DENY, Effect.ASK):
        return worst
    if all(part.effect is Effect.ALLOW for part in parts):
        return parts[0] if len(parts) == 1 else Verdict(Effect.ALLOW, parts[0].reason,
                                                         parts[0].source)
    return Verdict(None)
