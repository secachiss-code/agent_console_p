"""The typed caching policy of a project and the browser commands that read and change it."""

from __future__ import annotations

import msgspec

POLICY_VERSION = 1


class CacheValues(msgspec.Struct, frozen=True, kw_only=True, omit_defaults=True,
                  forbid_unknown_fields=True):
    """Values one level sets; ``None`` inherits from the next level."""

    conditional_reads: bool | None = None
    stable_context: bool | None = None
    provider_cache_mode: str | None = None
    ttl: str | None = None
    claude_main_ttl: str | None = None
    claude_subagent_ttl: str | None = None
    breakpoints: tuple[str, ...] | None = None
    cache_key_policy: str | None = None
    cache_key: str | None = None
    opencode_cache_format: str | None = None
    warming_enabled: bool | None = None
    warming_interval: str | None = None
    warming_duration: str | None = None
    warming_max_requests: int | None = None
    warming_budget_tokens: int | None = None
    min_quota_remaining: int | None = None


class CachePolicy(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    version: int = POLICY_VERSION
    rev: int = 0
    auto: bool = False
    diagnostics_enabled: bool = True
    diagnostic_detail: str = "basic"
    local_capacity_mib: int = 64
    local_ttl_s: int = 1800
    experiment_budget_tokens: int = 0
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
