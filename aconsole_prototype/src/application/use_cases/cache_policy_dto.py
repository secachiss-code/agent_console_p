"""What the policy logic knows of a CLI and of the observed requests, and its error."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Capability:
    """What the installed CLI of one profile offers."""

    kind: str
    """``claude``, ``codex``, ``opencode`` or empty for another CLI."""
    version: tuple[int, ...] | None = None
    version_text: str = ""


@dataclass(frozen=True, slots=True)
class CacheStats:
    """Observed requests of one agent kind, from the diagnostics of the project."""

    requests: int = 0
    mid_gap_requests: int = 0
    """Exact requests after a pause longer than 5 minutes and shorter than 1 hour."""
    mid_gap_write: int = 0
    """Cache writes of those requests: what a 1 hour lifetime could have read instead."""
    cache_write: int = 0
    write_1h: int = 0


class PolicyError(ValueError):
    pass
