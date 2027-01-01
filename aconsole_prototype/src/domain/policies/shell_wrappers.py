"""See through commands that only start another command.

``timeout 5 sudo x`` is judged as ``sudo x`` and ``bash -lc 'rm x'`` as
``rm x``. A wrapper used in a way this module does not know raises ``HiddenCommand``:
the command then goes to a person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from domain.policies.hidden_command import HiddenCommand

ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_INLINE_SHELLS = frozenset(("sh", "bash", "zsh", "dash", "fish", "ksh", "ash"))
_KEYWORDS = frozenset(("{", "}", "!", "if", "then", "elif", "else", "fi", "while", "until", "do",
                       "done", "esac", "coproc"))
_SHELL_FLAGS = frozenset(("--login", "--norc", "--noprofile", "--posix", "--version", "--help"))
_FIND_RUNS = frozenset(("-exec", "-execdir", "-ok", "-okdir"))


@dataclass(frozen=True, slots=True)
class _Wrapper:
    """Short options that take a value, long ones that do, and plain arguments to skip."""

    short: str = ""
    long: tuple[str, ...] = ()
    skip: int = 0
    refused: str = ""
    """Short options after which the real command is not known."""
    refused_long: str = ""
    """The shortest spelling of such a long option."""


_WRAPPERS = {
    "env": _Wrapper("uC", ("--unset", "--chdir"), refused="S",
                    refused_long="--sp"),
    "command": _Wrapper(),
    "builtin": _Wrapper(),
    "nohup": _Wrapper(),
    "setsid": _Wrapper(),
    "time": _Wrapper("f", ("--format",), refused="o", refused_long="--ou"),
    "timeout": _Wrapper("ks", ("--kill-after", "--signal"), skip=1),
    "nice": _Wrapper("n", ("--adjustment",)),
    "ionice": _Wrapper("cnpPu", ("--class", "--classdata")),
    "stdbuf": _Wrapper("ioe", ("--input", "--output", "--error")),
    "xargs": _Wrapper("aEInPLsd", ("--arg-file", "--delimiter", "--max-args", "--max-procs",
                                   "--max-chars", "--max-lines", "--replace", "--eof")),
}


@dataclass(frozen=True, slots=True)
class Unwrapped:
    words: tuple[str, ...]
    fed: bool = False
    """More arguments come from the input, so the targets are not all visible."""
    script: str | None = None
    """The text a shell runs instead of ``words``."""


def unwrap(words: list[str]) -> Unwrapped:
    rest, fed = list(words), False
    while rest:
        head = rest[0].lstrip("(")
        name = head.rsplit("/", 1)[-1]
        if not head or head in _KEYWORDS or ASSIGNMENT.match(head):
            rest = rest[1:]
        elif head == "case" and "in" in rest:
            rest = rest[rest.index("in") + 1:]
        elif head == "function" or (len(rest) > 1 and head.endswith(")")):
            # The body of ``f() {`` or of the branch ``x)`` follows.
            rest = rest[2 if head == "function" else 1:]
        elif name == "command" and len(rest) > 1 and rest[1] in ("-v", "-V"):
            return Unwrapped(("which", *rest[2:]), fed)
        elif name in _WRAPPERS:
            fed = fed or name == "xargs"
            rest = _inner(rest[1:], _WRAPPERS[name])
        else:
            rest[0] = head
            break
    found = tuple(rest)
    return Unwrapped(found, fed, _script(found) if found else None)


def started_by_find(words: tuple[str, ...]) -> list[list[str]]:
    """Commands of ``find … -exec``; the shell text already ends at ``;``."""
    found: list[list[str]] = []
    for index, word in enumerate(words):
        if word in _FIND_RUNS:
            rest = list(words[index + 1:])
            found.append(rest[:rest.index("+")] if "+" in rest else rest)
    return [command for command in found if command]


def _inner(args: list[str], wrapper: _Wrapper) -> list[str]:
    index = 0
    while index < len(args) and args[index].startswith("-"):
        arg = args[index]
        index += 1
        if arg == "--":
            break
        if arg.startswith("--"):
            name, mark, _value = arg.partition("=")
            if wrapper.refused_long and name.startswith(wrapper.refused_long):
                raise HiddenCommand
            # A long option may be shortened: --sig KILL.
            index += not mark and any(option.startswith(name) for option in wrapper.long)
            continue
        for position, letter in enumerate(arg[1:], start=2):
            if letter in wrapper.refused:
                raise HiddenCommand
            if letter in wrapper.short:
                index += position == len(arg)
                break
    while index < len(args) and ASSIGNMENT.match(args[index]):
        index += 1
    return args[index + wrapper.skip:]


def _script(words: tuple[str, ...]) -> str | None:
    """The text after ``-c``, however its option is spelled."""
    if words[0].rsplit("/", 1)[-1] not in _INLINE_SHELLS:
        return None
    inline, index = False, 1
    while index < len(words) and words[index][:1] in ("-", "+") and words[index] != "--":
        flags = words[index]
        if flags.startswith("--"):
            if flags not in _SHELL_FLAGS:
                raise HiddenCommand
        elif "o" in flags or "O" in flags:
            raise HiddenCommand
        inline = inline or (flags.startswith("-") and not flags.startswith("--") and "c" in flags)
        index += 1
    if not inline:
        return None
    index += index < len(words) and words[index] == "--"
    if index >= len(words):
        raise HiddenCommand
    return words[index]


__all__ = ["ASSIGNMENT", "Unwrapped", "started_by_find", "unwrap"]
