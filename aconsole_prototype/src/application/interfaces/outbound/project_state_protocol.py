"""The port that answers one question about the project from one consistent view.

Every answer carries ``StateFacts``, so a reader learns which state it describes.
The facts are counted by the storage: no answer needs the whole project.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from contracts.project_state_dto import LinkItem, SymbolItem
from domain.analysis.analysis_dto import EnabledCheck, FileRecord, LocatedFinding, Run
from domain.analysis.analysis_enums import FileState, SessionMark, TargetState
from domain.quality.finding_enums import FindingSeverity


@dataclass(frozen=True, slots=True)
class CheckFacts:
    check: EnabledCheck
    running: bool
    targets: Mapping[TargetState, int]
    reason: str
    """Why the first failed target failed."""
    unread: int
    """Files the check should read but the inventory could not."""


@dataclass(frozen=True, slots=True)
class StateFacts:
    revision: int
    state_seq: int
    observed_at_ms: int | None
    updating: bool
    """The index or the queue has not caught up with the files yet."""
    index_error: str | None
    checks: tuple[CheckFacts, ...]
    has_findings: bool


@dataclass(frozen=True, slots=True)
class SessionFacts:
    """Findings against the baseline; everything is zero before the first start."""

    started_revision: int | None = None
    started_at_ms: int | None = None
    appeared: Mapping[FindingSeverity, int] = field(default_factory=dict[FindingSeverity, int])
    without_base: int = 0


@dataclass(frozen=True, slots=True)
class ProjectSummary:
    facts: StateFacts
    files: Mapping[FileState, int]
    findings: Mapping[FindingSeverity, int]
    session: SessionFacts


@dataclass(frozen=True, slots=True)
class FindingsFilter:
    path: str = ""
    """A file, or a folder with everything below it."""
    rule: str = ""
    severity: str = ""
    appeared: bool = False
    """Only findings that are new or worse for the asking session."""
    extension: str = ""
    check_id: str = ""
    search: str = ""
    """A piece of the path, the rule or the message, in any case."""
    role: str = ""
    """Only files of this role in the code index (``source``, ``test``, ``ci``); empty for all."""


@dataclass(frozen=True, slots=True)
class MarkedFinding:
    position: int
    """Names the finding for the request of the next part."""
    item: LocatedFinding
    mark: SessionMark


@dataclass(frozen=True, slots=True)
class FindingsPart:
    facts: StateFacts
    version: str
    """Changes whenever the filtered list does."""
    total: int
    items: tuple[MarkedFinding, ...]


@dataclass(frozen=True, slots=True)
class FindingGroupRow:
    key: str
    extension_id: str
    check_id: str
    rule: str
    path: str
    """The file, or the folder below the asked parent; empty for other kinds."""
    leaf: bool
    """A file, not a folder."""
    errors: int
    warnings: int
    notes: int
    files: int
    sample: str
    """One message of the group, for a rule that has no title."""


@dataclass(frozen=True, slots=True)
class FindingGroups:
    facts: StateFacts
    version: str
    total: int
    files: int
    errors: int
    warnings: int
    notes: int
    groups: int
    rows: tuple[FindingGroupRow, ...]


@dataclass(frozen=True, slots=True)
class RunHistory:
    facts: StateFacts
    runs: tuple[Run, ...]
    blamed: frozenset[str]
    """Runs that a failed target still points at."""


@dataclass(frozen=True, slots=True)
class FileDetails:
    facts: StateFacts
    record: FileRecord | None
    outdated: bool
    symbols: tuple[SymbolItem, ...]
    links: tuple[LinkItem, ...]
    checks: Mapping[str, TargetState]
    findings: tuple[MarkedFinding, ...]


class IProjectStateSource(Protocol):
    async def summary(self, session_id: str | None) -> ProjectSummary: ...

    async def findings(
        self, session_id: str | None, chosen: FindingsFilter, *, after: int | None, limit: int,
    ) -> FindingsPart: ...

    async def groups(
        self, session_id: str | None, chosen: FindingsFilter, by: str, parent: str, *,
        offset: int, limit: int,
    ) -> FindingGroups: ...

    async def runs(self) -> RunHistory: ...

    async def file(self, session_id: str | None, path: str) -> FileDetails: ...
