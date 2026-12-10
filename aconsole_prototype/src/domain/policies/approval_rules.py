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
from domain.policies.shell_plan import command_name

_RANK = {Effect.ALLOW: 0, Effect.ASK: 1, Effect.DENY: 2}
_SAFE = frozenset(("ls", "cat", "head", "tail", "wc", "grep", "egrep", "rg", "pwd", "echo",
                   "printf", "which", "whereis", "file", "stat", "du", "df", "tree", "true",
                   "false", "date", "whoami", "id", "uname", "printenv", "basename", "dirname",
                   "realpath", "readlink", "sort", "uniq", "cut", "tr", "diff", "cmp", "jq",
                   "nl", "column", "test", "["))
_SAFE_GIT = frozenset(("status", "diff", "log", "show", "rev-parse", "ls-files", "blame",
                       "describe", "grep", "shortlog"))
_FIND_WRITES = frozenset(("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint",
                          "-fprintf", "-fls"))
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


def match_segment(segment: tuple[str, ...], rules: tuple[ApprovalRule, ...],
                  ) -> ApprovalRule | None:
    found: list[ApprovalRule] = []
    for rule in rules:
        if rule.kind not in ("", ActionKind.SHELL.value):
            continue
        tokens = _pattern_tokens(rule.pattern)
        if len(tokens) <= len(segment) and all(
            fnmatchcase(word, token) for word, token in zip(segment, tokens, strict=False)
        ):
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


def safe_segment(segment: tuple[str, ...]) -> bool:
    name = command_name(segment)
    if name == "git":
        sub = next((arg for arg in segment[1:] if not arg.startswith("-")), "")
        return sub in _SAFE_GIT
    if name == "find":
        return not any(arg in _FIND_WRITES for arg in segment)
    if name == "sed":
        return not any(arg.startswith(("-i", "--in-place")) for arg in segment)
    return name in _SAFE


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
