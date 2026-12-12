"""The port that hands a reader one consistent view of the project state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from contracts.project_state_dto import LinkItem, SymbolItem
from domain.analysis.analysis_dto import (
    Baseline,
    EnabledCheck,
    FileRecord,
    LocatedFinding,
    Run,
    Target,
)


@dataclass(frozen=True, slots=True)
class ProjectState:
    revision: int
    state_seq: int
    observed_at_ms: int | None
    updating: bool
    """The index or the queue has not caught up with the files yet."""
    index_error: str | None
    files: Mapping[str, FileRecord]
    checks: tuple[EnabledCheck, ...]
    running: frozenset[tuple[str, str]]
    targets: tuple[Target, ...]
    findings: tuple[LocatedFinding, ...]
    runs: tuple[Run, ...]
    baseline: Baseline | None


@dataclass(frozen=True, slots=True)
class FileDetails:
    outdated: bool
    symbols: tuple[SymbolItem, ...]
    links: tuple[LinkItem, ...]


class IProjectStateSource(Protocol):
    async def state(self, session_id: str | None) -> ProjectState: ...

    async def file(self, path: str) -> FileDetails: ...
