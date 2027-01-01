"""Recognize simple commands that only read, or only edit, known project paths.

This check is stricter than the read-only preset: every argument must be one
whose effect is understood. An option that writes a file or starts a program,
a path outside the project, or an unexpanded variable fails the check.
"""

from __future__ import annotations

import re

from domain.policies.approval_paths import absolute, inside
from domain.policies.shell_plan import ShellPlan, command_name

_TEXT_ONLY = frozenset(("echo", "printf", "true", "false", "pwd", "whoami", "id", "uname", "which",
                        "basename", "dirname"))
_READERS = frozenset(("ls", "cat", "head", "tail", "wc", "grep", "egrep", "rg", "stat", "du", "df",
                      "tree", "sort", "uniq", "cut", "tr", "diff", "cmp", "jq", "nl", "realpath",
                      "readlink", "file", "find", "test", "["))
_TAKES_PATTERN = frozenset(("grep", "egrep", "rg", "find", "tr", "jq", "echo", "printf"))
_GIT = frozenset(("status", "diff", "log", "show", "rev-parse", "ls-files", "blame", "describe",
                  "shortlog", "grep"))
_GIT_REFUSED = ("--output", "--ext-diff", "--textconv", "--no-index", "--contents",
                "--open-files-in-pager")
_REFUSED: dict[str, tuple[str, ...]] = {
    "sort": ("-o", "--output", "--compress-program", "-T", "--temporary-directory",
             "--files0-from"),
    "wc": ("--files0-from",),
    "du": ("--files0-from",),
    "tree": ("-o", "--output"),
    "rg": ("--pre", "--hostname-bin", "--search-zip", "-z"),
    "file": ("-C", "--compile", "-m", "--magic-file"),
    "find": ("-exec", "-ok", "-delete", "-fprint", "-fls", "-files0-from"),
    "printf": ("-v",),
}
_EDITORS = frozenset(("mkdir", "touch", "cp", "mv"))
_EDIT_OPTIONS = re.compile(r"^-[pvnrRafi]+$")
_SED_LINES = re.compile(r"^\d+(,\d+)?p$")
_DATE_SHOWS = re.compile(r"^(\+.*|-u|--utc|-R|-I[a-z]*|--iso-8601(=[a-z]+)?)$")
_VARIABLE = re.compile(r"\$[A-Za-z_{(0-9@*?!#$-]")


def expands(word: str) -> bool:
    """True when the shell may replace ``word`` by text we cannot see."""
    return bool(_VARIABLE.search(word)) or any(mark in word for mark in "*?[{")


def is_verified_read(segment: tuple[str, ...], base: str, root: str) -> bool:
    if "/" in segment[0]:
        return False
    name, args = command_name(segment), segment[1:]
    if any(_VARIABLE.search(arg) for arg in args):
        return False
    if name in _TEXT_ONLY:
        return not _refused(name, args)
    if name == "date":
        return all(_DATE_SHOWS.match(arg) for arg in args)
    if not inside(base, root):
        return False
    if name == "git":
        return _git_reads(args, base, root)
    if name == "sed":
        return (len(args) > 1 and args[0] == "-n" and bool(_SED_LINES.match(args[1]))
                and not any(arg.startswith("-") or expands(arg) for arg in args[2:])
                and _stays(args[2:], base, root))
    if name not in _READERS or _refused(name, args):
        return False
    if name == "uniq" and sum(not arg.startswith("-") for arg in args) > 1:
        return False
    if name not in _TAKES_PATTERN and name != "[" and any(expands(arg) for arg in args):
        return False
    return _stays(args, base, root)


def _git_reads(args: tuple[str, ...], base: str, root: str) -> bool:
    words = iter(args)
    sub = next(words, "")
    while sub in ("--no-pager", "-C"):
        base = absolute(next(words, "/"), base) if sub == "-C" else base
        sub = next(words, "")
    rest = tuple(words)
    if sub not in _GIT or not inside(base, root):
        return False
    # Only ``git grep`` reads -O as "open in a pager"; for others it is an order file.
    refused = (*_GIT_REFUSED, "-O") if sub == "grep" else _GIT_REFUSED
    return not _refuses(rest, refused) and _stays(rest, base, root)


def only_reads(plan: ShellPlan, index: int, base: str, root: str) -> bool:
    """The read-only preset: nothing around the command may change what it does."""
    return (index not in plan.fed and index not in plan.assigned and not plan.compound
            and all(inside(absolute(target, base), root) and not expands(target)
                    for target in plan.reads)
            and is_verified_read(plan.segments[index], base, root))


def is_known_edit(segment: tuple[str, ...], base: str, root: str) -> bool:
    if "/" in segment[0] or command_name(segment) not in _EDITORS:
        return False
    paths = [arg for arg in segment[1:] if not arg.startswith("-")]
    options = [arg for arg in segment[1:] if arg.startswith("-")]
    return (bool(paths) and all(_EDIT_OPTIONS.match(option) for option in options)
            and not any(expands(path) for path in paths)
            and all(inside(absolute(path, base), root) for path in paths))


def _refused(name: str, args: tuple[str, ...]) -> bool:
    return _refuses(args, _REFUSED.get(name, ()))


def _refuses(args: tuple[str, ...], options: tuple[str, ...]) -> bool:
    for arg in args:
        for option in options:
            if arg.startswith(option):
                return True
            # Programs accept a shortened long option: --outp for --output.
            if arg.startswith("--") and len(arg) > 2 and option.startswith(arg.partition("=")[0]):
                return True
            # -no and other clusters may hide a short option.
            if len(option) == 2 and arg.startswith("-") and not arg.startswith("--") \
                    and option[1] in arg[1:]:
                return True
    return False


def _stays(args: tuple[str, ...], base: str, root: str) -> bool:
    for arg in args:
        if not arg.startswith("-"):
            if arg != "/dev/null" and not inside(absolute(arg, base), root):
                return False
        elif "/" in arg or "~" in arg:
            _, mark, value = arg.partition("=")
            if not mark or not inside(absolute(value, base), root):
                return False
    return True
