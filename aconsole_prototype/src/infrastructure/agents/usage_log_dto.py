"""Where one browser session's CLI writes its per-request token usage."""

from __future__ import annotations

from enum import StrEnum

import msgspec


class UsageLogKind(StrEnum):
    CLAUDE_TRANSCRIPT = "claude"
    CODEX_ROLLOUT = "codex"


class UsageLogSource(msgspec.Struct, frozen=True, kw_only=True):
    """A provider log file, as the daemon can read it, bound to one session."""

    kind: UsageLogKind
    path: str
    session_id: str
