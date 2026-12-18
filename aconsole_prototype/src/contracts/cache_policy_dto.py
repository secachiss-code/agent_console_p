"""The typed caching policy of a project and the browser commands that read and change it."""

from __future__ import annotations

import msgspec

POLICY_VERSION = 1


class CacheValues(msgspec.Struct, frozen=True, kw_only=True, omit_defaults=True,
                  forbid_unknown_fields=True):
    """Values one level sets; ``None`` inherits from the next level."""

    conditional_reads: bool | None = None
    ttl: str | None = None
    claude_main_ttl: str | None = None
    claude_subagent_ttl: str | None = None
    opencode_cache_format: str | None = None
    warming_enabled: bool | None = None
    warming_interval: str | None = None
    warming_duration: str | None = None
    warming_max_requests: int | None = None
    """Caps the warming window at this many intervals."""
    min_quota_remaining: int | None = None
    """Percent of the subscription window that must remain for warming to be passed at launch."""


class CachePolicy(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``models`` are keyed ``provider/model``: only the OpenCode launch uses them."""

    version: int = POLICY_VERSION
    rev: int = 0
    auto: bool = False
    diagnostics_enabled: bool = True
    """Off: new requests get no rows in ``cache_request_diagnostics``; the ledger is kept."""
    local_capacity_mib: int = 64
    local_ttl_s: int = 1800
    defaults: CacheValues = msgspec.field(default_factory=CacheValues)
    profiles: dict[str, CacheValues] = msgspec.field(default_factory=dict[str, CacheValues])
    models: dict[str, CacheValues] = msgspec.field(default_factory=dict[str, CacheValues])


class CacheSettingsReadParams(msgspec.Struct, frozen=True, kw_only=True,
                              forbid_unknown_fields=True):
    session_id: str


class CacheSettingsConfigureParams(msgspec.Struct, frozen=True, kw_only=True,
                                   forbid_unknown_fields=True):
    """Replace the policy saved at ``expected_rev``; ``context_economy`` is the old switch."""

    session_id: str
    expected_rev: int
    policy: CachePolicy
    context_economy: bool | None = None


class CacheLocalClearParams(msgspec.Struct, frozen=True, kw_only=True,
                            forbid_unknown_fields=True):
    session_id: str
