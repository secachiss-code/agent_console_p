"""Answers about the live project state: the same for the browser, CLI and MCP."""

from __future__ import annotations

import msgspec


class Freshness(msgspec.Struct, frozen=True, kw_only=True):
    """Which state an answer describes, and why it may be incomplete."""

    revision: int
    state_seq: int
    observed_at_ms: int | None
    """When the files were last compared with the index."""
    health: str
    """``updating``, ``no_checks``, ``partial``, ``findings`` or ``clean``."""
    incomplete: tuple[str, ...] = ()
    """Why the state is not fully checked; empty when it is."""


class FileCoverage(msgspec.Struct, frozen=True, kw_only=True):
    files: int
    parsed: int
    syntax_errors: int
    unread: int
    """Files that were too large or could not be read."""


class CheckStatus(msgspec.Struct, frozen=True, kw_only=True):
    extension_id: str
    check_id: str
    title: str
    kind: str
    trigger: str
    running: bool
    checked: int
    pending: int
    failed: int
    unread: int
    reason: str = ""
    """Why the last run failed."""


class SeverityCounts(msgspec.Struct, frozen=True, kw_only=True):
    errors: int = 0
    warnings: int = 0
    notes: int = 0


class SessionCounts(msgspec.Struct, frozen=True, kw_only=True):
    """Findings that appeared or grew since the session started."""

    session_id: str
    started_revision: int | None
    """``None`` until the first agent of the session starts."""
    started_at_ms: int | None
    appeared: int
    errors: int
    warnings: int
    without_base: int


class ProjectStatus(msgspec.Struct, frozen=True, kw_only=True):
    freshness: Freshness
    coverage: FileCoverage
    checks: tuple[CheckStatus, ...]
    totals: SeverityCounts
    failed_checks: int
    session: SessionCounts | None = None


class FindingItem(msgspec.Struct, frozen=True, kw_only=True):
    extension_id: str
    check_id: str
    rule: str
    severity: str
    path: str
    line: int
    column: int
    message: str
    since_start: str = ""
    """``new``, ``worse``, ``known`` or ``no_base`` for the asking session."""
    truncated: bool = False
    """The message was shortened to fit the answer; ``detail: full`` returns more of it."""


class FindingsPage(msgspec.Struct, frozen=True, kw_only=True):
    freshness: Freshness
    total: int
    items: tuple[FindingItem, ...]
    next_cursor: str | None = None
    detail: str = "full"
    """``compact`` (at most 8 KiB) or ``full`` (at most 32 KiB)."""
    truncated: bool = False


class FunctionItem(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    path: str
    line: int
    calls: int
    total_ms: float
    own_ms: float


class MeasurementItem(msgspec.Struct, frozen=True, kw_only=True):
    """What a profiler measured; a list of runs carries only the heaviest functions."""

    scenario: str
    duration_ms: float
    function_count: int
    functions: tuple[FunctionItem, ...]


class RunItem(msgspec.Struct, frozen=True, kw_only=True):
    run_id: str
    extension_id: str
    check_id: str
    kind: str
    state: str
    revision: int
    current: bool
    """Whether the run saw the newest revision of the project."""
    files: int
    started_at_ms: int
    finished_at_ms: int | None
    reason: str
    measurement: MeasurementItem | None = None


class RunsPage(msgspec.Struct, frozen=True, kw_only=True):
    freshness: Freshness
    total: int
    items: tuple[RunItem, ...]
    next_cursor: str | None = None


class SymbolItem(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    kind: str
    line_start: int
    line_end: int


class LinkItem(msgspec.Struct, frozen=True, kw_only=True):
    direction: str
    """``out``: this file refers to ``path``; ``in``: ``path`` refers to this file."""
    kind: str
    path: str


class FileContext(msgspec.Struct, frozen=True, kw_only=True):
    freshness: Freshness
    path: str
    state: str
    error: str
    digest: str
    checks: dict[str, str]
    """State of each check for this file: ``fresh``, ``pending`` or ``failed``."""
    symbols_outdated: bool
    """The symbols and links belong to an earlier version of the file."""
    symbols: tuple[SymbolItem, ...]
    links: tuple[LinkItem, ...]
    findings: tuple[FindingItem, ...]
    truncated: bool = False
    detail: str = "full"
    """``compact`` (at most 8 KiB) or ``full``; a truncated compact answer has more in full."""


class StatusQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    pass


class FindingsQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    path: str = ""
    """A file, or a folder with everything below it."""
    rule: str = ""
    severity: str = ""
    since_start: bool = False
    limit: int = 20
    cursor: str = ""
    detail: str = ""
    """``compact`` or ``full``; empty takes the project's setting (full for the browser)."""


class RunsQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    run_id: str = ""
    failed: bool = False
    """Only the last failed runs of enabled checks."""
    limit: int = 20
    cursor: str = ""


class FileQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    path: str
    detail: str = ""
    """``compact`` or ``full``; empty takes the project's setting (full for the browser)."""
