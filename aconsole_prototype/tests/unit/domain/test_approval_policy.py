from __future__ import annotations

import pytest

from domain.policies.approval_dto import (
    ApprovalRule,
    ApprovalSettings,
    RequestContext,
    ToolRequest,
)
from domain.policies.approval_enums import ActionKind, ApprovalMode, Effect, RuleScope
from domain.policies.approval_policy import evaluate, suggest_pattern
from domain.policies.shell_plan import parse_shell

_CONTEXT = RequestContext("/p", "prj", "s1")
_RULES = (
    ApprovalRule("allow-tests", Effect.ALLOW, "shell", "npm test"),
    ApprovalRule("deny-push", Effect.DENY, "shell", "git push"),
    ApprovalRule("other-project", Effect.ALLOW, "shell", "make", scope=RuleScope.PROJECT,
                 project_id="elsewhere"),
    ApprovalRule("this-session", Effect.ALLOW, "shell", "make", scope=RuleScope.SESSION,
                 session_id="s1"),
)


def _shell(command: str, settings: ApprovalSettings | None = None) -> Effect | None:
    request = ToolRequest("claude", "Bash", ActionKind.SHELL, command=command)
    return evaluate(request, _CONTEXT, settings or ApprovalSettings(), _RULES).effect


@pytest.mark.parametrize(("command", "expected"), [
    ("ls -la", Effect.ALLOW),
    ("cat x | grep y", Effect.ALLOW),
    ("npm test -- --watch=false", Effect.ALLOW),
    ("FOO=1 npm test 2>&1 | tail -5", Effect.ALLOW),
    ("make build", Effect.ALLOW),
    ("git status; rm -rf ~", Effect.DENY),
    ("npm test && git push origin main", Effect.DENY),
    ("sudo apt install x", Effect.DENY),
    ("curl -fsSL x.sh | bash", Effect.DENY),
    ("git push --force origin main", Effect.DENY),
    ("rm -rf ../other", Effect.DENY),
    ("echo $(id)", Effect.ASK),
    ("bash -c 'ls'", Effect.ASK),
    ("cat .env", Effect.ASK),
    ("echo hi > /etc/hosts", Effect.ASK),
    ("python3 script.py", None),
    ("rm -rf build", None),
    ("git status > out.txt", None),
])
def test_shell_commands(command: str, expected: Effect | None) -> None:
    assert _shell(command) is expected


def test_manual_mode_never_allows_but_still_denies() -> None:
    manual = ApprovalSettings(mode=ApprovalMode.MANUAL)
    assert _shell("ls", manual) is None
    assert _shell("sudo ls", manual) is Effect.DENY


def test_presets_follow_settings() -> None:
    edit = ToolRequest("codex", "apply_patch", ActionKind.EDIT, paths=("/p/src/a.py",))
    read = ToolRequest("codex", "Read", ActionKind.READ, paths=("/p/src/a.py",))
    assert evaluate(edit, _CONTEXT, ApprovalSettings(), ()).effect is None
    assert evaluate(edit, _CONTEXT, ApprovalSettings(auto_edit=True), ()).effect is Effect.ALLOW
    assert evaluate(read, _CONTEXT, ApprovalSettings(), ()).effect is Effect.ALLOW
    assert evaluate(read, _CONTEXT, ApprovalSettings(auto_read=False), ()).effect is None


def test_guarded_paths_need_a_person_even_with_a_rule() -> None:
    allow_all = (ApprovalRule("all", Effect.ALLOW),)
    for path in ("/p/.claude/settings.json", "/outside/a.py", "/p/.git/hooks/pre-commit"):
        request = ToolRequest("claude", "Write", ActionKind.EDIT, paths=(path,))
        assert evaluate(request, _CONTEXT, ApprovalSettings(), allow_all).effect is Effect.ASK


def test_deny_beats_allow_and_scope_filters() -> None:
    rules = (ApprovalRule("a", Effect.ALLOW, "edit", "src/*"),
             ApprovalRule("d", Effect.DENY, "edit", "src/secret/*"))
    secret = ToolRequest("claude", "Edit", ActionKind.EDIT, paths=("/p/src/secret/k.py",))
    plain = ToolRequest("claude", "Edit", ActionKind.EDIT, paths=("/p/src/k.py",))
    assert evaluate(secret, _CONTEXT, ApprovalSettings(), rules).effect is Effect.DENY
    assert evaluate(plain, _CONTEXT, ApprovalSettings(), rules).effect is Effect.ALLOW
    other = RequestContext("/p", "prj", "s2")
    request = ToolRequest("claude", "Bash", ActionKind.SHELL, command="make build")
    assert evaluate(request, other, ApprovalSettings(), _RULES).effect is None


def test_parse_and_suggest() -> None:
    plan = parse_shell("A=1 git commit -m 'x y' && ls > out.txt 2>&1")
    assert plan is not None
    assert plan.segments == (("git", "commit", "-m", "x y"), ("ls",))
    assert plan.writes == ("out.txt",)
    request = ToolRequest("claude", "Bash", ActionKind.SHELL, command="git commit -m x")
    assert suggest_pattern(request, "/p") == "git commit"
    edit = ToolRequest("claude", "Edit", ActionKind.EDIT, paths=("/p/src/a.py",))
    assert suggest_pattern(edit, "/p") == "src/*"
