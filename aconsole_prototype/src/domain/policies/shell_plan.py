"""Split a shell command into the simple commands it runs.

A rule for ``git status`` must not allow ``git status; rm -rf ~``. The policy
therefore judges every simple command of a list or pipeline on its own. Text
that can hide another command (command substitution, process substitution,
heredocs, ``eval``) is not split: ``parse_shell`` returns ``None`` and the
request always goes to a person. Wrappers such as ``timeout`` and ``sh -c`` are
opened by ``shell_wrappers``.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field

from domain.policies.hidden_command import HiddenCommand
from domain.policies.shell_wrappers import ASSIGNMENT, started_by_find, unwrap

_HIDDEN = ("`", "$(", "<(", ">(", "<<")
_SEPARATORS = frozenset((";", "&&", "||", "|", "&", "|&", ";;"))
_CONTROL = frozenset(("{", "}", "!", "if", "then", "elif", "else", "fi", "for", "while", "until",
                      "do", "done", "case", "esac", "select", "function", "coproc", "[[", "time"))
_STREAMS = frozenset(("/dev/null", "/dev/stdout", "/dev/stderr"))
_HIDING = frozenset(("eval", "exec", "source", "."))
_MAX_DEPTH = 4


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
    spelled: tuple[tuple[str, ...], ...] = ()
    """Each segment as written, with its wrappers: a rule may name either form."""
    fed: frozenset[int] = frozenset()
    """Segments whose remaining arguments come from the input (``xargs``, ``find -exec``)."""
    assigned: frozenset[int] = frozenset()
    """Segments that run with changed environment variables."""


@dataclass(slots=True)
class _Draft:
    segments: list[tuple[str, ...]] = field(default_factory=list[tuple[str, ...]])
    spelled: list[tuple[str, ...]] = field(default_factory=list[tuple[str, ...]])
    writes: list[str] = field(default_factory=list[str])
    reads: list[str] = field(default_factory=list[str])
    piped: list[int] = field(default_factory=list[int])
    fed: set[int] = field(default_factory=set[int])
    assigned: set[int] = field(default_factory=set[int])
    compound: bool = False
    assigns: bool = False

    def add(self, words: list[str], depth: int, *, fed: bool = False) -> None:
        """Add the command that ``words`` really runs."""
        closes = words[-1].endswith(")") and "(" not in words[-1].lstrip("(")
        self.compound = self.compound or words[0] in _CONTROL or words[0].startswith("(") \
            or words[-1].endswith(")")
        if closes:
            words = [*words[:-1], words[-1].rstrip(")")]
        opened = unwrap(words)
        fed = fed or opened.fed
        before = words[:-len(opened.words)] if opened.words else words
        assigns = any(ASSIGNMENT.match(word) for word in before)
        self.assigns = self.assigns or assigns
        if not opened.words:
            # A lone assignment may change PATH for everything after it.
            self.compound = self.compound or assigns
            return
        # ``f() {`` may give a known name another meaning, so nothing here is plain any more.
        self.compound = self.compound or any(word.endswith(")") for word in before)
        if opened.script is not None:
            inner = _parse(opened.script, depth + 1)
            start = len(self.segments)
            self.segments += inner.segments
            self.spelled += [tuple(words)] * len(inner.segments)
            self.writes += inner.writes
            self.reads += inner.reads
            self.piped += [start + index for index in inner.piped]
            self.fed |= set(range(start, len(self.segments))) if fed \
                else {start + index for index in inner.fed}
            self.compound = self.compound or inner.compound
            self.assigns = self.assigns or inner.assigns
            self.assigned |= set(range(start, len(self.segments))) if assigns \
                else {start + index for index in inner.assigned}
            return
        if command_name(opened.words) in _HIDING:
            raise HiddenCommand
        if command_name(opened.words) == "find":
            for command in started_by_find(opened.words):
                self.add(command, depth, fed=True)
        if fed:
            self.fed.add(len(self.segments))
        if assigns:
            self.assigned.add(len(self.segments))
        self.segments.append(opened.words)
        self.spelled.append(tuple(words))


def parse_shell(command: str) -> ShellPlan | None:
    try:
        draft = _parse(command, 0)
    except (HiddenCommand, ValueError):
        return None
    if not draft.segments:
        return None
    return ShellPlan(tuple(draft.segments), tuple(draft.writes), tuple(draft.piped),
                     tuple(draft.reads), draft.compound, draft.assigns, tuple(draft.spelled),
                     frozenset(draft.fed), frozenset(draft.assigned))


def _parse(command: str, depth: int) -> _Draft:
    text = command.strip()
    if not text or "\n" in text or depth > _MAX_DEPTH or any(mark in text for mark in _HIDDEN):
        raise HiddenCommand
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    tokens = list(lexer)
    draft = _Draft()
    current: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _SEPARATORS:
            count = len(draft.segments)
            if current:
                draft.add(current, depth)
                current = []
            if token in ("|", "|&") and len(draft.segments) > count:
                draft.piped.append(len(draft.segments) - 1)
        elif _is_redirect(token):
            if current and current[-1].isdigit():
                _ = current.pop()
            target = tokens[index + 1] if index + 1 < len(tokens) else ""
            index += 1
            if target and not target.isdigit() and target != "-" and target not in _STREAMS:
                (draft.writes if ">" in token else draft.reads).append(target)
        else:
            current.append(token)
        index += 1
    if current:
        draft.add(current, depth)
    return draft


def _is_redirect(token: str) -> bool:
    return bool(token) and set(token) <= set("<>&|") and ("<" in token or ">" in token)


def command_name(segment: tuple[str, ...]) -> str:
    return segment[0].rsplit("/", 1)[-1] if segment else ""
