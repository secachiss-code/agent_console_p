"""Built-in limits that no rule can lift.

A guard returns ``deny`` for actions that are never right for a coding agent
and ``ask`` for actions a person must see even when a rule would allow them.
The ``allow`` mode keeps the refusals and drops the questions.
"""

from __future__ import annotations

from domain.policies.approval_dto import ToolRequest, Verdict
from domain.policies.approval_enums import ActionKind, Effect
from domain.policies.approval_paths import absolute, inside, is_agent_control, is_secret
from domain.policies.shell_plan import ShellPlan, command_name

_PRIVILEGED = frozenset(("sudo", "su", "doas", "pkexec", "shutdown", "reboot", "poweroff",
                         "halt", "run0", "systemctl", "mount", "umount", "chroot"))
_DOWNLOADERS = frozenset(("curl", "wget"))
_INTERPRETERS = frozenset(("sh", "bash", "zsh", "dash", "python", "python3", "perl", "ruby",
                           "node", "fish"))
_WIDE_TARGETS = frozenset(("/", "~", "~/", "*", "/*", "$HOME", "${HOME}", "..", "../", "."))

GUARD_DESCRIPTIONS = (
    "sudo, su, systemctl, mount and other privileged commands are refused",
    "rm -r on /, ~, $HOME, '..', '*' or outside the project is refused",
    "git push --force, --force-with-lease, --mirror and git push +ref are refused",
    "curl or wget piped into a shell or interpreter is refused",
    "dd or redirects to /dev/sd*, /dev/nvme* are refused",
    "secrets (.env, ~/.ssh, keys, tokens) ask, except in the allow mode",
    "agent settings and hooks (.claude/, .codex/, .mcp.json, .husky/, .git/) ask, except in the "
    + "allow mode",
    "edits outside the project ask, except in the allow mode",
    "hidden commands ($(...), backticks, heredocs, eval) ask; the allow mode runs them unread, so "
    + "the refusals above do not see what is inside",
)


def guard(request: ToolRequest, plan: ShellPlan | None, root: str) -> Verdict:
    base = request.cwd or root
    if request.kind is ActionKind.SHELL:
        if plan is None:
            return Verdict(Effect.ASK, "The command hides other commands", "guard")
        bases = _folders(plan, base)
        shell = _shell_guard(plan, bases, root)
        if shell.effect is not None:
            return shell
        places = frozenset((*bases, base))
        written = _path_guard(_from(plan.writes, places), root, writing=True)
        if written.effect is not None:
            return written
        args = [arg for segment in plan.segments for arg in segment[1:]
                if not arg.startswith("-")]
        return _path_guard((*_from((*args, *plan.reads), places), *request.linked), root,
                           writing=False)
    return _path_guard(request.paths, root, writing=request.kind is ActionKind.EDIT)


def _folders(plan: ShellPlan, base: str) -> tuple[str, ...]:
    """The folder each command runs in, as far as plain ``cd`` shows it."""
    found: list[str] = []
    for segment in plan.segments:
        found.append(base)
        if command_name(segment) in ("cd", "pushd"):
            target = next((arg for arg in segment[1:] if not arg.startswith("-")), "~")
            base = base if target.startswith("$") and target != "$HOME" else \
                absolute("~" if target == "$HOME" else target, base)
    return tuple(found)


def _from(words: tuple[str, ...], places: frozenset[str]) -> tuple[str, ...]:
    return tuple(absolute(word, place) for word in words for place in sorted(places))


def _shell_guard(plan: ShellPlan, bases: tuple[str, ...], root: str) -> Verdict:
    for index, segment in enumerate(plan.segments):
        name = command_name(segment)
        if name in _PRIVILEGED or name.startswith("mkfs"):
            return _deny(f"'{name}' is a privileged command")
        if name == "rm" and _recursive(segment) and _wide(segment[1:], bases[index], root):
            return _deny("Recursive rm outside the project")
        if name == "rm" and _recursive(segment) and index in plan.fed:
            return Verdict(Effect.ASK, "Recursive rm of files named by another command", "guard")
        if name == "git" and _force_push(segment):
            return _deny("Force push rewrites shared history")
        if name == "dd" and any(arg.startswith("of=/dev/") for arg in segment):
            return _deny("dd writes to a device")
        if name in _DOWNLOADERS and any(
                command_name(plan.segments[later]) in _INTERPRETERS
                for later in _fed_by(plan, index)):
            return _deny("Downloaded code is piped into an interpreter")
    if any(target.startswith("/dev/") and target not in ("/dev/null", "/dev/stdout",
                                                         "/dev/stderr") for target in plan.writes):
        return _deny("Redirect writes to a device")
    return Verdict(None)


def _fed_by(plan: ShellPlan, index: int) -> list[int]:
    """The commands after ``index`` in the same pipeline."""
    found: list[int] = []
    while index in plan.piped and index + 1 < len(plan.segments):
        index += 1
        found.append(index)
    return found


def _path_guard(paths: tuple[str, ...], root: str, *, writing: bool) -> Verdict:
    for path in paths:
        if is_secret(path):
            return Verdict(Effect.ASK, f"Touches a secret: {path}", "guard")
        if writing and is_agent_control(path):
            return Verdict(Effect.ASK, f"Changes agent settings: {path}", "guard")
        if writing and not inside(path, root):
            return Verdict(Effect.ASK, f"Writes outside the project: {path}", "guard")
    return Verdict(None)


def _recursive(segment: tuple[str, ...]) -> bool:
    for arg in segment[1:]:
        if arg.startswith("--r"):
            return True
        if arg.startswith("-") and not arg.startswith("--") and ("r" in arg or "R" in arg):
            return True
    return False


def _wide(args: tuple[str, ...], base: str, root: str) -> bool:
    for arg in args:
        if arg.startswith("-"):
            continue
        if arg in _WIDE_TARGETS or arg.startswith(("~", "$")):
            return True
        target = absolute(arg, base)
        if not inside(target, root) or target == root.rstrip("/"):
            return True
    return False


def _force_push(segment: tuple[str, ...]) -> bool:
    if "push" not in segment:
        return False
    for arg in segment[segment.index("push") + 1:]:
        if arg.startswith(("+", "--force", "--mi")):
            return True
        # -fu is -f -u; what follows -o is its value.
        if arg.startswith("-") and not arg.startswith("--") and "f" in arg.partition("o")[0]:
            return True
    return False


def _deny(reason: str) -> Verdict:
    return Verdict(Effect.DENY, reason, "guard")
