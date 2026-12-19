"""What a token usage report covers and what one project database answered for it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

SLOT_MS = 15 * 60 * 1000
"""Every time zone is a whole number of quarter hours away from UTC."""


@dataclass(frozen=True, slots=True)
class UsageQuery:
    """What one report covers. ``session_id`` narrows a project to one work session."""

    tz: ZoneInfo
    start: date
    end: date
    """The exclusive end date."""
    bucket: str = "day"
    session_id: str | None = None
    agents: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    session_ids: tuple[str, ...] = ()
    project_ids: tuple[str, ...] = ()

    def edge_ms(self, day: date) -> int:
        """The local midnight that begins ``day``, in UTC milliseconds."""
        return int(datetime(day.year, day.month, day.day, tzinfo=self.tz).timestamp() * 1000)

    @property
    def start_ms(self) -> int:
        return self.edge_ms(self.start)

    @property
    def end_ms(self) -> int:
        return self.edge_ms(self.end)


@dataclass(frozen=True, slots=True)
class UsageSlot:
    slot_ms: int
    owner: str
    agent: str
    model: str
    events: int
    requests: int
    unknown: int
    """Rows whose number of requests is not known."""
    fresh: int
    cache_write: int
    cache_read: int
    output: int
    plan_id: str | None = None
    plan_node_id: str | None = None
    attempt_no: int | None = None
    plan_title: str | None = None
    cost_usd_est: float | None = None
    node_title: str | None = None


@dataclass(frozen=True, slots=True)
class CacheCell:
    """Requests of one agent, model, pause, cause and lifetime with their cache counters.

    ``cause`` is ``none`` for requests without a diagnostics row (old rows,
    snapshots of unknown request count)."""

    agent: str
    model: str
    gap: str
    cause: str
    origin: str
    ttl: str
    requests: int
    with_read: int
    fresh: int
    cache_write: int
    cache_read: int
    output: int
    write_5m: int | None
    write_1h: int | None
    inconsistent: int = 0


@dataclass(frozen=True, slots=True)
class SourceState:
    agent: str
    provider_session_id: str
    work_session_id: str
    state: str
    detail: str
    complete: bool
    conflicts: int = 0


@dataclass(frozen=True, slots=True)
class ProjectUsage:
    """What one database answered inside one read transaction."""

    project_id: str
    slots: tuple[UsageSlot, ...]
    sources: tuple[SourceState, ...] | None
    """``None``: this database keeps no sources (a revision before 0012)."""
    names: Mapping[str, str] = field(default_factory=dict[str, str])
    orphans: tuple[str, ...] = ()
    """Titles of sessions with neither a source nor saved usage."""
    notes: tuple[str, ...] = ()
    deliveries: tuple[tuple[str, str, int, int, int, int], ...] = ()
    """``(mode, tool, answers, bytes, truncated, unchanged)`` of project answers to agents."""
    cache: tuple[CacheCell, ...] | None = None
    """``None``: this database keeps no cache diagnostics (a revision before 0023)."""
