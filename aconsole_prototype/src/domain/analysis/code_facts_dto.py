"""What the index knows about a file besides its symbols: language, role and functions.

``language`` and ``role`` are independent: ``reader.py`` and ``test_reader.py``
are both Python and belong to different groups. Each verdict keeps the reason it
was made, so a card can explain it and a person can override it for a project.
"""

from __future__ import annotations

from dataclasses import dataclass, field

ROLES: tuple[str, ...] = (
    "source", "test", "ci", "docs", "config", "generated", "dependency", "other")
"""``source``, ``test`` and ``ci`` have their own filters; the rest show under «Все»."""

PART_KINDS: tuple[str, ...] = (
    "base", "condition", "loop", "case", "except", "ternary", "boolean")


@dataclass(frozen=True, slots=True)
class Verdict:
    """A language or a role with where it came from: ``extension``, ``name``, ``override``…"""

    value: str
    source: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class RoleHints:
    """Project facts that come before naming conventions."""

    overrides: tuple[tuple[str, str], ...] = ()
    """``(path or folder/, role)`` set by a person; the longest match wins."""
    test_roots: tuple[str, ...] = ()
    """Folders named by the test tool configuration (``testpaths``)."""


NO_HINTS = RoleHints()


@dataclass(frozen=True, slots=True)
class BranchPoint:
    """One construct that adds a path: its kind and line."""

    kind: str
    line: int


@dataclass(frozen=True, slots=True)
class FunctionMetric:
    """Cyclomatic complexity of one function: 1 + every branch point it owns.

    Nested functions are measured on their own and do not add to the parent.
    """

    qualname: str
    name: str
    line_start: int
    line_end: int
    points: tuple[BranchPoint, ...] = ()
    test: bool = False
    """A test function inside a source file, such as Rust ``#[test]``."""

    @property
    def complexity(self) -> int:
        return 1 + len(self.points)

    def parts(self) -> dict[str, int]:
        found = {"base": 1}
        for point in self.points:
            found[point.kind] = found.get(point.kind, 0) + 1
        return found


@dataclass(frozen=True, slots=True)
class FileMetrics:
    """``status``: ``ok``, ``unsupported`` (no parser for the language) or ``syntax_error``."""

    status: str
    functions: tuple[FunctionMetric, ...] = field(default=())
    inline_tests: int = 0
