"""Decide one agent tool call: guards first, then rules and presets, then the mode.

The result is ``allow``, ``deny``, ``ask`` (a person must decide) or no
opinion (``effect is None``): the CLI then follows its own permission flow.
"""

from __future__ import annotations

import posixpath
from dataclasses import replace

from domain.policies.approval_dto import (
    ApprovalRule,
    ApprovalSettings,
    RequestContext,
    ToolRequest,
    Verdict,
)
from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect, RiskLevel
from domain.policies.approval_guards import guard
from domain.policies.approval_modes import DEFAULT_MODES, decide_by_default, highest
from domain.policies.approval_paths import absolute, own_view, relative
from domain.policies.approval_risk import assess_parts, assess_request
from domain.policies.approval_rules import (
    applicable,
    match_path,
    match_segment,
    match_tool,
    preset_path,
    suggest_segment,
)
from domain.policies.shell_plan import ShellPlan, parse_shell
from domain.policies.shell_reads import only_reads

_RANK = {Effect.ALLOW: 0, Effect.ASK: 1, Effect.DENY: 2}


def evaluate(request: ToolRequest, context: RequestContext, settings: ApprovalSettings,
             rules: tuple[ApprovalRule, ...]) -> Verdict:
    root = context.root
    request = replace(request, command=own_view(request.command, root),
                      cwd=own_view(request.cwd, root), detail=own_view(request.detail, root),
                      paths=tuple(own_view(path, root) for path in request.paths))
    plan = parse_shell(request.command) if request.kind is ActionKind.SHELL else None
    guarded = guard(request, plan, context.root)
    whole, grades = assess_request(request, plan, context), assess_parts(request, plan, context)
    level = RiskLevel.HIGH if guarded.effect is not None else highest((whole, *grades)).level
    if guarded.effect is Effect.DENY:
        return replace(guarded, level=level)
    mine = applicable(rules, request.agent, context)
    if settings.mode in DEFAULT_MODES:
        saved = _saved_rules(request, plan, context, mine)
        return replace(decide_by_default(saved, grades, whole, guarded, settings), level=level)
    return replace(_by_rules_and_presets(request, plan, context, settings, mine, guarded),
                   level=level)


def _saved_rules(request: ToolRequest, plan: ShellPlan | None, context: RequestContext,
                 mine: tuple[ApprovalRule, ...]) -> tuple[Verdict | None, ...]:
    """The saved rule for each part, in the order of ``assess_parts``."""
    if request.kind is ActionKind.SHELL:
        if plan is None:
            return (None,)
        base = request.cwd or context.root
        return (*(_from_rule(match_segment(plan, index, mine), " ".join(segment))
                  for index, segment in enumerate(plan.segments)),
                *(_from_rule(match_path(path, ActionKind.EDIT, mine, context), path)
                  for path in (absolute(target, base) for target in plan.writes)))
    if request.kind in (ActionKind.EDIT, ActionKind.READ) and request.paths:
        return tuple(_from_rule(match_path(path, request.kind, mine, context), path)
                     for path in request.paths)
    text = f"{request.tool} {request.detail}".strip()
    return (_from_rule(match_tool(text, request.kind, mine), request.tool),)


def _by_rules_and_presets(request: ToolRequest, plan: ShellPlan | None, context: RequestContext,
                          settings: ApprovalSettings, mine: tuple[ApprovalRule, ...],
                          guarded: Verdict) -> Verdict:
    parts: list[Verdict] = []
    if request.kind is ActionKind.SHELL:
        if plan is not None:
            safe = settings.auto_safe_shell and not request.linked
            base = request.cwd or context.root
            for index, segment in enumerate(plan.segments):
                parts.append(_from_rule(match_segment(plan, index, mine), " ".join(segment))
                             or _preset(safe and only_reads(plan, index, base, context.root),
                                        "read-only command"))
            for target in plan.writes:
                path = absolute(target, base)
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
