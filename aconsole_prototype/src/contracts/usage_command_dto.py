"""Browser commands that read saved token usage (``usage.read``, ``usage.events``)."""

from __future__ import annotations

import msgspec


class UsagePeriod(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Calendar dates in the zone of the request; ``to`` is exclusive."""

    start: str = msgspec.field(name="from")
    end: str = msgspec.field(name="to")


class UsageFilters(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    agent: tuple[str, ...] = ()
    model: tuple[str, ...] = ()
    session_ids: tuple[str, ...] = ()
    project_ids: tuple[str, ...] = ()


class UsageReadParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str
    scope: str = "project"
    tz: str = "UTC"
    period: UsagePeriod | None = None
    bucket: str = "day"
    filters: UsageFilters = msgspec.field(default_factory=UsageFilters)


class UsageEventsParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str
    scope: str = "project"
    tz: str = "UTC"
    period: UsagePeriod | None = None
    filters: UsageFilters = msgspec.field(default_factory=UsageFilters)
    limit: int = 50
    cursor: str = ""


class UsageConfigureParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Turn «Экономия контекста» of the project on or off."""

    session_id: str
    context_economy: bool
