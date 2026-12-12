"""Split a shell command into the simple commands it runs.

A rule for ``git status`` must not allow ``git status; rm -rf ~``. The policy
therefore judges every simple command of a list or pipeline on its own. Text
that can hide another command (command substitution, process substitution,
heredocs, ``eval``, ``sh -c``) is not split: ``parse_shell`` returns ``None``
and the request always goes to a person.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

_HIDDEN = ("`", "$(", "<(", ">(", "<<")
_SEPARATORS = frozenset((";", "&&", "||", "|", "&", "|&", ";;"))
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPERS = frozenset(("env", "command", "builtin", "nohup", "time"))
_CONTROL = frozenset(("{", "}", "!", "if", "then", "elif", "else", "fi", "for", "while", "until",
                      "do", "done", "case", "esac", "select", "function", "coproc", "[[", "time"))
_STREAMS = frozenset(("/dev/null", "/dev/stdout", "/dev/stderr"))
_INLINE_SHELLS = frozenset(("sh", "bash", "zsh", "dash", "fish", "ksh"))


@dataclass(frozen=True, slots=True)
class ShellPlan:
    """Simple commands in order, files written by redirects, and pipe links."""

    segments: tuple[tuple[str, ...], ...]
    writes: tuple[str, ...]
    piped: tuple[int, ...]
    """Indexes ``i`` such that segment ``i`` feeds segment ``i + 1`` by a pipe."""
    reads: tuple[str, ...] = ()
    """Files read by ``<`` redirects."""
    compound: bool = False
    """Subshells, groups, loops or conditions: the split is not the whole truth."""
    assigns: bool = False
    """Some command runs with changed environment variables."""


def parse_shell(command: str) -> ShellPlan | None:
    text = command.strip()
    if not text or "\n" in text or any(marker in text for marker in _HIDDEN):
        return None
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    segments: list[tuple[str, ...]] = []
    writes: list[str] = []
    reads: list[str] = []
    assigns = False
    piped: list[int] = []
    current: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _SEPARATORS:
            if current:
                segments.append(_strip(current))
                current = []
                if token in ("|", "|&"):
                    piped.append(len(segments) - 1)
        elif _is_redirect(token):
            if current and current[-1].isdigit():
                _ = current.pop()
            target = tokens[index + 1] if index + 1 < len(tokens) else ""
            index += 1
            if target and not target.isdigit() and target != "-" and target not in _STREAMS:
                (writes if ">" in token else reads).append(target)
        else:
            assigns = assigns or bool(_ASSIGNMENT.match(token) and not any(
                not _ASSIGNMENT.match(word) and word not in _WRAPPERS for word in current))
            current.append(token)
        index += 1
    if current:
        segments.append(_strip(current))
    segments = [segment for segment in segments if segment]
    if not segments or any(_hides_command(segment) for segment in segments):
        return None
    compound = any(segment[0] in _CONTROL or segment[0].startswith("(")
                   or segment[-1].endswith(")") for segment in segments)
    return ShellPlan(tuple(segments), tuple(writes), tuple(piped), tuple(reads), compound, assigns)


def _is_redirect(token: str) -> bool:
    return bool(token) and set(token) <= set("<>&|") and ("<" in token or ">" in token)


def _strip(tokens: list[str]) -> tuple[str, ...]:
    start = 0
    while start < len(tokens) and (
        _ASSIGNMENT.match(tokens[start]) or tokens[start] in _WRAPPERS
    ):
        start += 1
    return tuple(tokens[start:])


def _hides_command(segment: tuple[str, ...]) -> bool:
    head = segment[0].rsplit("/", 1)[-1]
    if head in ("eval", "exec", "source", "."):
        return True
    return head in _INLINE_SHELLS and "-c" in segment[1:]


def command_name(segment: tuple[str, ...]) -> str:
    return segment[0].rsplit("/", 1)[-1] if segment else ""
