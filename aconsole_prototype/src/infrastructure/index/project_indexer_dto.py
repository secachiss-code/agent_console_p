"""Progress of one project's code index as shown in the Index panel."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class IndexState(StrEnum):
    IDLE = "idle"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class IndexStatus:
    """Counters of the last finished pass plus the state of the current one."""

    state: IndexState
    files: int = 0
    symbols: int = 0
    parsed: int = 0
    removed: int = 0
    skipped: tuple[str, ...] = ()
    updated_at_epoch_ms: int | None = None
    checked_at_epoch_ms: int | None = None
    """When the files were last compared with the index, changed or not."""
    duration_ms: int | None = None
    error: str | None = None
