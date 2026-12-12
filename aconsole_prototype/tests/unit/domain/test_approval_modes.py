"""The modes with a default answer, the risk levels, and the older settings."""

from __future__ import annotations

from dataclasses import replace

import pytest

from domain.policies.approval_dto import (
    ApprovalRule,
    ApprovalSettings,
    RequestContext,
    ToolRequest,
    Verdict,
)
from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect, RiskLevel
from domain.policies.approval_policy import evaluate

_CONTEXT = RequestContext("/p", "prj", "s1")
_LOW, _MEDIUM, _HIGH = RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH
_A, _D, _Q = Effect.ALLOW, Effect.DENY, Effect.ASK


def _shell(command: str, cwd: str = "") -> ToolRequest:
    return ToolRequest("claude", "Bash", ActionKind.SHELL, command=command, cwd=cwd)


def _paths(kind: ActionKind, *paths: str) -> ToolRequest:
    return ToolRequest("claude", "Tool", kind, paths=paths)


def _judge(request: ToolRequest, mode: ApprovalMode, threshold: RiskLevel = _LOW,
           *rules: ApprovalRule) -> Verdict:
    settings = ApprovalSettings(mode=mode, risk_threshold=threshold)
    return evaluate(request, _CONTEXT, settings, rules)


_EDIT, _READ = ActionKind.EDIT, ActionKind.READ
_MATRIX = [
    # request, level, allow mode, risk up to low, risk up to medium
    (_paths(_READ, "/p/a.py"), _LOW, _A, _A, _A),
    (_shell("git status && grep -rn foo src | head -5"), _LOW, _A, _A, _A),
    (_shell("cat a.py 2>/dev/null"), _LOW, _A, _A, _A),
    (_paths(_EDIT, "/p/a.py"), _MEDIUM, _A, _Q, _A),
    (_shell("mkdir -p src/new && ls src"), _MEDIUM, _A, _Q, _A),
    (_shell("cat a.py > copy.py"), _MEDIUM, _A, _Q, _A),
    (_paths(_READ, "/etc/hosts"), _HIGH, _A, _Q, _Q),
    (_shell("cat /etc/hosts"), _HIGH, _A, _Q, _Q),
    (_shell("ls && npm test"), _HIGH, _A, _Q, _Q),
    (_shell("LD_PRELOAD=x.so ls"), _HIGH, _A, _Q, _Q),
    (_shell("sort -o b a"), _HIGH, _A, _Q, _Q),
    (_shell("git diff --output=x"), _HIGH, _A, _Q, _Q),
    (_shell("find . -delete"), _HIGH, _A, _Q, _Q),
    (_shell("cat $FILE"), _HIGH, _A, _Q, _Q),
    (ToolRequest("claude", "WebFetch", ActionKind.WEB), _HIGH, _A, _Q, _Q),
    (ToolRequest("claude", "mcp__x__y", ActionKind.MCP), _HIGH, _A, _Q, _Q),
    (replace(_shell("ls"), escalated=True), _HIGH, _A, _Q, _Q),
    # Not fully known or built-in questions: only the allow mode runs these without a person.
    (_shell("echo $(id)"), _HIGH, _A, _Q, _Q),
    (_shell("(sudo id)"), _HIGH, _A, _Q, _Q),
    (_shell("for f in a b; do rm $f; done"), _HIGH, _A, _Q, _Q),
    (_shell("cd / && rm -rf home"), _HIGH, _A, _Q, _Q),
    (_shell("echo x > $HOME/.bashrc"), _HIGH, _A, _Q, _Q),
    (_shell("cp a .claude/settings.json"), _HIGH, _A, _Q, _Q),
    (_shell("cd .git/hooks && cp a pre-commit"), _HIGH, _A, _Q, _Q),
    (_shell("cat < .env"), _HIGH, _A, _Q, _Q),
    (_paths(_EDIT, "/outside/a.py"), _HIGH, _A, _Q, _Q),
    (_paths(_EDIT), _HIGH, _A, _Q, _Q),
    (ToolRequest("claude", "Mystery", ActionKind.OTHER), _HIGH, _A, _Q, _Q),
    (replace(_shell(""), recognized=False), _HIGH, _A, _Q, _Q),
    # Built-in refusals.
    (_shell("ls; sudo id"), _HIGH, _D, _D, _D),
    (_shell("rm -rf .."), _HIGH, _D, _D, _D),
]


@pytest.mark.parametrize(("request_", "level", "allow", "low", "medium"), _MATRIX)
def test_mode_matrix(request_: ToolRequest, level: RiskLevel, allow: Effect, low: Effect,
                     medium: Effect) -> None:
    verdicts = (_judge(request_, ApprovalMode.ALLOW), _judge(request_, ApprovalMode.RISK),
                _judge(request_, ApprovalMode.RISK, _MEDIUM))
    assert [verdict.effect for verdict in verdicts] == [allow, low, medium]
    assert {verdict.level for verdict in verdicts} == {level}
    assert all(verdict.reason and verdict.source for verdict in verdicts)
    assert _judge(request_, ApprovalMode.DENY).effect is Effect.DENY


def test_rules_count_in_every_default_mode_but_presets_do_not() -> None:
    allow = ApprovalRule("a", Effect.ALLOW, "shell", "npm test")
    ask = ApprovalRule("q", Effect.ASK, "shell", "npm")
    deny = ApprovalRule("d", Effect.DENY, "shell", "npm test")
    request = _shell("npm test")
    for mode in (ApprovalMode.ALLOW, ApprovalMode.DENY, ApprovalMode.RISK):
        assert _judge(request, mode, _LOW, allow).effect is Effect.ALLOW
        assert _judge(request, mode, _LOW, allow, ask).effect is Effect.ASK
        assert _judge(request, mode, _LOW, allow, ask, deny).effect is Effect.DENY
    settings = ApprovalSettings(mode=ApprovalMode.DENY, auto_read=True, auto_edit=True)
    assert evaluate(_shell("ls"), _CONTEXT, settings, ()).effect is Effect.DENY
    # A rule for one part does not cover the other.
    assert _judge(_shell("npm test && make"), ApprovalMode.DENY, _LOW, allow).effect is Effect.DENY
    assert _judge(_shell("npm test | tail -5"), ApprovalMode.RISK, _LOW, allow).effect \
        is Effect.ALLOW


def test_builtin_question_and_unknown_format_outrank_an_allow_rule() -> None:
    anything = ApprovalRule("all", Effect.ALLOW)
    for mode in (ApprovalMode.DENY, ApprovalMode.RISK):
        for path in ("/outside/a.py", "/p/.env", "/p/.claude/settings.json"):
            assert _judge(_paths(_EDIT, path), mode, _LOW, anything).effect is Effect.ASK
        odd = ToolRequest("claude", "X", ActionKind.OTHER, recognized=False)
        assert _judge(odd, mode, _LOW, anything).effect is Effect.ASK
        assert _judge(_shell("sudo ls"), mode, _LOW, anything).effect is Effect.DENY


def test_relative_paths_start_at_the_working_folder_and_stop_at_the_root() -> None:
    assert _judge(_shell("cat ../a.py", "/p/src"), ApprovalMode.RISK).effect is Effect.ALLOW
    assert _judge(_shell("cat ../../a.py", "/p/src"), ApprovalMode.RISK).effect is Effect.ASK
    assert _judge(_shell("ls", "/elsewhere"), ApprovalMode.RISK).effect is Effect.ASK
    assert _judge(_shell("rm -rf ../..", "/p/src"), ApprovalMode.ALLOW).effect is Effect.DENY
    assert _judge(_shell("echo x > ../b", "/p/src"), ApprovalMode.RISK, _MEDIUM).effect \
        is Effect.ALLOW


def test_allow_mode_asks_only_by_a_saved_ask_rule() -> None:
    hidden = _shell("for f in a b; do cat $f; done > /tmp/out")
    assert _judge(hidden, ApprovalMode.ALLOW).effect is Effect.ALLOW
    assert _judge(_paths(_EDIT, "/p/.env"), ApprovalMode.ALLOW).effect is Effect.ALLOW
    ask = ApprovalRule("q", Effect.ASK, "edit", ".env")
    assert _judge(_paths(_EDIT, "/p/.env"), ApprovalMode.ALLOW, _LOW, ask).effect is Effect.ASK
    assert _judge(_shell("sudo ls"), ApprovalMode.ALLOW).effect is Effect.DENY


def test_the_container_view_of_the_project_is_inside_it() -> None:
    assert _judge(_paths(_EDIT, "/run/host/p/a.py"), ApprovalMode.RISK, _MEDIUM).effect \
        is Effect.ALLOW
    assert _judge(_shell("cd /run/host/p/src && ls", "/run/host/p"), ApprovalMode.RISK).effect \
        is Effect.ALLOW
    assert _judge(_paths(_EDIT, "/run/host/q/a.py"), ApprovalMode.RISK, _MEDIUM).effect \
        is Effect.ASK
