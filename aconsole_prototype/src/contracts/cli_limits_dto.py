"""Usage windows exposed without account identifiers or credentials."""

from enum import StrEnum

import msgspec


class CliLimitStatus(StrEnum):
    READY = "ready"
    WAITING = "waiting"
    UNAVAILABLE = "unavailable"
    UNSUPPORTED = "unsupported"


class CliQuotaWindow(msgspec.Struct, frozen=True):
    label: str
    used_percent: float
    resets_at: int | None


class RunningCliLimits(msgspec.Struct, frozen=True):
    session_id: str
    profile_id: str
    status: CliLimitStatus
    windows: tuple[CliQuotaWindow, ...]
    updated_at: int | None
    busy: bool = False
