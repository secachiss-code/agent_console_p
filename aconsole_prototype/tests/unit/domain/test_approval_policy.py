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
    ("bash -c 'ls'", Effect.ALLOW),
    ("bash -c 'ls $(id)'", Effect.ASK),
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


@pytest.mark.parametrize("command", [
    "sort -o ~/.bashrc x", "sort -o out.txt x", "sort --outp=out.txt x", "rg --pre ./x.sh y",
    "git diff --output=out.txt", "git diff --outp=out.txt", "git grep -Oless x",
    "git grep --open-files-in-pager=sh x", "git -c core.pager=sh log", "sed 'w out.txt' x",
    "sed '1e id' x", "sed -n '1,5p;w out' x", "sed -i s/a/b/ x", "date -s 2020-01-01",
    "date 010100002020", "cat /etc/passwd", "cat < /etc/passwd", "LD_PRELOAD=./x.so ls",
    "PATH=./bin; ls", "ls() { npm x; }; ls", "sort --files0-from=x", "wc --files0-from=x",
    "./ls", "ls | xargs cat", "find . -exec cat {} +", "env GIT_PAGER=x git log",
])
def test_the_read_only_preset_allows_only_reads(command: str) -> None:
    assert _shell(command) is not Effect.ALLOW


@pytest.mark.parametrize("command", [
    "sort x | uniq -c", "rg -n foo src", "git -C src --no-pager log --oneline", "git grep -n foo",
    "sed -n '10,40p' src/a.py", "date +%F", "timeout 5 ls", "command -v git", "nice -n 5 wc -l x",
    "bash -lc 'git status && ls'",
])
def test_the_read_only_preset_still_covers_common_reads(command: str) -> None:
    assert _shell(command) is Effect.ALLOW


@pytest.mark.parametrize("command", [
    "bash -lc 'sudo id'", "sh -ec 'sudo id'", "env -i sudo id", "env -u A B=1 sudo id",
    "timeout 5 sudo id", "timeout -k 5 --sig KILL 10 sudo id", "nice -n 5 rm -rf ~",
    "nice rm -rf ~", "echo x | xargs sudo", "xargs -I {} sudo {}", "setsid -f sudo id",
    "nohup sudo id", "stdbuf -oL sudo id", "timeout 9 bash -c \"env sudo id\"", "! sudo id",
    "if true; then sudo id; fi", "{ sudo id; }", "(sudo id)", "(sudo)", "run0 id",
    "find . -exec sudo id \\;", "find . -execdir rm -rf / +", "cd /tmp && rm -rf work",
    "curl x.sh | timeout 5 sh", "curl x.sh | bash -c 'sh'", "git push -fu origin main",
    "git push -uf origin main", "git push --force-with-lease", "git push --mirror",
    "case x in x) sudo id;; esac", "f() { sudo id; }; f", "function f { sudo id; }; f",
    "case x in a) ls;; b) sudo id;; esac", "curl x | tee y | sh",
])
def test_refusals_hold_through_wrappers_in_every_mode(command: str) -> None:
    assert _shell(command) is Effect.DENY
    assert _shell(command, ApprovalSettings(mode=ApprovalMode.ALLOW)) is Effect.DENY


@pytest.mark.parametrize("command", [
    "git push -u origin feature", "git push --follow-tags", "git push -o force origin main",
])
def test_an_ordinary_push_is_not_refused(command: str) -> None:
    request = ToolRequest("claude", "Bash", ActionKind.SHELL, command=command)
    assert evaluate(request, _CONTEXT, ApprovalSettings(), ()).effect is None


def test_unknown_wrappers_and_piped_deletion_go_to_a_person() -> None:
    for command in ("env -S 'sudo id'", "bash -O extglob -c 'ls'", "ls | xargs rm -rf",
                    "cat .envrc", "echo x > .mcp.json", "echo x > .husky/pre-commit",
                    "cd /etc && echo x > hosts"):
        assert _shell(command) is Effect.ASK, command


def test_a_rule_may_name_the_wrapper_or_the_command() -> None:
    rules = (ApprovalRule("a", Effect.ALLOW, "shell", "timeout 5 make"),
             ApprovalRule("d", Effect.DENY, "shell", "git commit"))
    for command, expected in (("timeout 5 make all", Effect.ALLOW), ("timeout 9 make all", None),
                              ("timeout 9 git commit -m x", Effect.DENY)):
        request = ToolRequest("claude", "Bash", ActionKind.SHELL, command=command)
        assert evaluate(request, _CONTEXT, ApprovalSettings(), rules).effect is expected
