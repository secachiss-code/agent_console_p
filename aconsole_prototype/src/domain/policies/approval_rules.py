"""Match remembered rules and built-in presets against one part of a request.

A shell command is judged per simple command, an edit or read per path. Among
the rules that match one part, Deny beats Ask and Ask beats Allow, whatever
their scope: a refusal set anywhere always holds.
"""

from __future__ import annotations

import shlex
from fnmatch import fnmatchcase

from domain.policies.approval_dto import ApprovalRule, ApprovalSettings, RequestContext
from domain.policies.approval_enums import ActionKind, Effect, RuleScope
from domain.policies.approval_paths import absolute, inside, relative
from domain.policies.shell_plan import ShellPlan, command_name

_RANK = {Effect.ALLOW: 0, Effect.ASK: 1, Effect.DENY: 2}
_SUBCOMMAND_TOOLS = frozenset(("git", "npm", "pnpm", "yarn", "bun", "cargo", "uv", "pip",
                               "pip3", "docker", "podman", "kubectl", "go", "dotnet", "make",
                               "gh", "poetry", "npx"))


def applicable(rules: tuple[ApprovalRule, ...], agent: str, context: RequestContext,
               ) -> tuple[ApprovalRule, ...]:
    def fits(rule: ApprovalRule) -> bool:
        if rule.agent and rule.agent != agent:
            return False
        if rule.scope is RuleScope.PROJECT:
            return rule.project_id == context.project_id
        if rule.scope is RuleScope.SESSION:
            return rule.session_id == context.session_id
        return True

    return tuple(rule for rule in rules if fits(rule))


def strongest(rules: list[ApprovalRule]) -> ApprovalRule | None:
    return max(rules, key=lambda rule: _RANK[rule.effect], default=None)


def match_segment(plan: ShellPlan, index: int, rules: tuple[ApprovalRule, ...],
                  ) -> ApprovalRule | None:
    """A rule may name the command itself or the way it is started (``timeout 5 make``)."""
    found: list[ApprovalRule] = []
    spellings = (plan.segments[index], plan.spelled[index])
    for rule in rules:
        if rule.kind not in ("", ActionKind.SHELL.value):
            continue
        tokens = _pattern_tokens(rule.pattern)
        if any(len(tokens) <= len(words) and all(
            fnmatchcase(word, token) for word, token in zip(words, tokens, strict=False)
        ) for words in spellings):
            found.append(rule)
    return strongest(found)


def match_path(path: str, kind: ActionKind, rules: tuple[ApprovalRule, ...],
               context: RequestContext) -> ApprovalRule | None:
    rel = relative(path, context.root)
    found = [rule for rule in rules if rule.kind in ("", kind.value) and (
        not rule.pattern or fnmatchcase(rel, rule.pattern)
        or fnmatchcase(path, absolute(rule.pattern, context.root)))]
    return strongest(found)


def match_tool(text: str, kind: ActionKind, rules: tuple[ApprovalRule, ...],
               ) -> ApprovalRule | None:
    found = [rule for rule in rules if rule.kind in ("", kind.value)
             and (not rule.pattern or fnmatchcase(text, rule.pattern))]
    return strongest(found)


def preset_path(path: str, kind: ActionKind, settings: ApprovalSettings, root: str) -> bool:
    if not inside(path, root):
        return False
    if kind is ActionKind.READ:
        return settings.auto_read
    return kind is ActionKind.EDIT and settings.auto_edit


def suggest_segment(segment: tuple[str, ...]) -> str:
    """A short prefix a person may remember: ``git commit``, ``npm test``, ``pytest -q``."""
    if len(segment) > 1 and command_name(segment) in _SUBCOMMAND_TOOLS \
            and not segment[1].startswith("-"):
        return shlex.join(segment[:2])
    return shlex.join(segment)


def _pattern_tokens(pattern: str) -> tuple[str, ...]:
    try:
        tokens = shlex.split(pattern)
    except ValueError:
        tokens = pattern.split()
    while tokens and tokens[-1] in ("*", "**"):
        _ = tokens.pop()
    return tuple(tokens)
