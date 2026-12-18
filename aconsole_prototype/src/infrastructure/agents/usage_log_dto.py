"""Provider sessions, their read position, and what one read returned."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from contracts.cli_limits_dto import CliQuotaWindow
from infrastructure.agents.cache_observation import CacheObservation


class UsageLogKind(StrEnum):
    CLAUDE_TRANSCRIPT = "claude"
    CODEX_ROLLOUT = "codex"
    OPENCODE_SESSION = "opencode"


class UsageLogSource(msgspec.Struct, frozen=True, kw_only=True):
    """A binding saved in settings before state revision 0012."""

    kind: UsageLogKind
    path: str
    session_id: str


class UsageSource(msgspec.Struct, frozen=True, kw_only=True):
    """One provider session bound to one AConsole session."""

    kind: UsageLogKind
    provider_session_id: str
    session_id: str
    path: str | None = None
    executable: str | None = None


class UsageCursor(msgspec.Struct, frozen=True, kw_only=True, omit_defaults=True):
    """The confirmed position. Logs use ``offset``, OpenCode the last settled message."""

    offset: int = 0
    ordinal: int = 0
    """Before 0.2.24: the count of Codex records; kept only to read old positions."""
    last_total: dict[str, int | None] | None = None
    model: str = ""
    last_message: str = ""
    generation: int = 0
    """How many times the log was found rotated, truncated or rewritten."""
    device: int = 0
    inode: int = 0
    tail: str = ""
    """A digest of the bytes just before ``offset``: the history this position continues."""
    keyed: bool = False
    """Every event taken from this source carries its provider request key."""
    gap: str = ""
    """Why some usage of this source is not counted; empty when nothing is missing."""
    last_usage: dict[str, int | None] | None = None
    """Codex: the last ``last_token_usage`` that came without a cumulative total."""
    active: bool = False
    """Codex: the log moved on since the last token record."""
    canonical: bool = False
    """Codex: the rollout gives ``token_usage_record`` lines; they are the facts."""
    pending: dict[str, object] | None = None
    """Codex 0.2.27: a held snapshot (key, last, total, at); counted once at the next read."""
    flags: tuple[str, ...] = ()
    """Events since the last request that can change the cached prefix."""
    effort: str = ""
    mode: str = ""
    thread: str = ""
    """Codex: the thread of the last canonical record; a new thread starts its own total."""
    meta: bool = False
    """Codex: the rollout's ``session_meta`` was seen; another one means it was resumed."""


@dataclass(frozen=True, slots=True)
class UsageBatch:
    events: tuple[TokenUsageEvent, ...]
    cursor: UsageCursor
    more: bool = False
    """The read stopped at its size limit; read again from ``cursor``."""
    unfinished: bool = False
    """The provider is still writing the last message."""
    quota: tuple[tuple[int, tuple[CliQuotaWindow, ...]], ...] = ()
    observations: tuple[CacheObservation, ...] = ()
    """Prompt cache facts of the events, by their provider request key."""


@dataclass(frozen=True, slots=True)
class StoredUsageSource:
    source: UsageSource
    cursor: UsageCursor
    state: str
    detail: str = ""
    complete: bool = False
