"""Provider sessions, their read position, and what one read returned."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent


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
    last_total: dict[str, int | None] | None = None
    model: str = ""
    last_message: str = ""


@dataclass(frozen=True, slots=True)
class UsageBatch:
    events: tuple[TokenUsageEvent, ...]
    cursor: UsageCursor
    more: bool = False
    """The read stopped at its size limit; read again from ``cursor``."""
    unfinished: bool = False
    """The provider is still writing the last message."""


@dataclass(frozen=True, slots=True)
class StoredUsageSource:
    source: UsageSource
    cursor: UsageCursor
    state: str
    detail: str = ""
    complete: bool = False
