"""The caching policy of a project: manual values, «Авто», precedence and what applies.

The policy is typed and versioned. Project defaults may be overridden for one
registered profile and for one exact model (``provider/model`` or the model
name); the value in force comes from the model, else the profile, else the
project, else the built-in default. A built-in default keeps the native
behaviour of the CLI: AConsole changes nothing until a person or «Авто»
chooses otherwise.

Each field has a support status per agent kind, from what the installed CLI
offers (``capability``):

* ``supported``: AConsole applies it through a documented interface it checked
  (Claude Code ``promptCacheTtl`` from 2.1.242, the MCP answers of AConsole);
* ``documented``: the CLI documents it, AConsole passes it at launch, but the
  effect is not confirmed by measurement (OpenCode cache settings, warming);
* ``unknown``: the CLI version could not be read;
* ``unsupported``: no interface (Codex TTL and breakpoints, Claude warming).

«Авто» never writes into the manual values. It enables what costs nothing
(conditional reads, stable context) and changes a paid setting only with at
least ``MIN_OBSERVATIONS`` comparable requests and a positive expected effect;
it never turns warming on. Launch-time fields apply at the next launch of an
agent.
"""

from __future__ import annotations

from application.use_cases.cache_launch_settings import claude_settings, opencode_settings
from application.use_cases.cache_policy_dto import CacheStats, Capability, PolicyError
from application.use_cases.cache_policy_rules import parse_version, validate
from contracts.cache_policy_dto import POLICY_VERSION, CachePolicy, CacheValues

__all__ = ["POLICY_VERSION", "CachePolicy", "CacheStats", "CacheValues", "Capability",
           "PolicyError", "claude_settings", "opencode_settings", "parse_version", "validate"]

MIN_OBSERVATIONS = 10
CLAUDE_TTL_VERSION = (2, 1, 242)
LAUNCH_FIELDS = frozenset((
    "provider_cache_mode", "ttl", "claude_main_ttl", "claude_subagent_ttl", "breakpoints",
    "cache_key_policy", "cache_key", "opencode_cache_format", "warming_enabled",
    "warming_interval", "warming_duration", "warming_max_requests"))


DEFAULTS = CacheValues(
    conditional_reads=False, stable_context=True, provider_cache_mode="default", ttl="default",
    claude_main_ttl="default", claude_subagent_ttl="default", breakpoints=(),
    cache_key_policy="default", cache_key="", opencode_cache_format="default",
    warming_enabled=False, warming_interval="auto", warming_duration="30m",
    warming_max_requests=7, warming_budget_tokens=0, min_quota_remaining=20)


def support(field: str, capability: Capability) -> tuple[str, str]:
    """``(status, reason)`` of one field for the CLI of a profile."""
    kind = capability.kind
    if field in ("conditional_reads", "stable_context"):
        return "supported", "AConsole forms these answers itself"
    if field in ("claude_main_ttl", "claude_subagent_ttl"):
        if kind != "claude":
            return "unsupported", "Only Claude Code has these settings"
        if capability.version is None:
            return "unknown", "The version of Claude Code could not be read"
        if capability.version < CLAUDE_TTL_VERSION:
            return "unsupported", "Claude Code 2.1.242 or newer is needed"
        return "supported", f"promptCacheTtl of Claude Code {capability.version_text}"
    if field in ("opencode_cache_format", "warming_enabled", "warming_interval",
                 "warming_duration", "warming_max_requests", "ttl"):
        if kind == "opencode":
            return "documented", "OpenCode settings at launch; the effect is not yet measured"
        if field == "ttl" and kind == "claude":
            return "unsupported", "Claude Code takes claude_main_ttl and claude_subagent_ttl"
        return "unsupported", "This CLI offers no such setting"
    if field in ("provider_cache_mode", "breakpoints", "cache_key_policy", "cache_key"):
        return "unsupported", "The CLI forms its own requests; only the direct API lab uses this"
    if field in ("warming_budget_tokens", "min_quota_remaining"):
        return "supported", "Limits of warming"
    return "unknown", ""


def resolve(policy: CachePolicy, profile: str, model: str = "") -> dict[str, tuple[object, str]]:
    """``field -> (value, source)``: model, profile, project or default."""
    levels = (("model", policy.models.get(model) if model else None),
              ("profile", policy.profiles.get(profile)), ("project", policy.defaults))
    found: dict[str, tuple[object, str]] = {}
    for field in CacheValues.__struct_fields__:
        for source, values in levels:
            value = getattr(values, field) if values is not None else None
            if value is not None:
                found[field] = (value, source)
                break
        else:
            found[field] = (getattr(DEFAULTS, field), "default")
    return found


def auto_choice(
    field: str, capability: Capability, stats: CacheStats,
) -> tuple[object, str] | None:
    """What «Авто» picks for one field, with its reason; ``None`` leaves the manual value."""
    if field in ("conditional_reads", "stable_context"):
        return True, "Free: smaller repeated answers and a stable order"
    if field == "warming_enabled":
        return False, "Warming costs requests; «Авто» does not turn it on"
    if field == "claude_main_ttl" and capability.kind == "claude":
        if stats.requests < MIN_OBSERVATIONS:
            return "default", f"Fewer than {MIN_OBSERVATIONS} observed requests"
        if stats.write_1h * 2 >= stats.cache_write > 0:
            return "default", "Claude Code already writes the cache for 1 hour"
        # A 1h write costs 2x input instead of 1.25x; a pause of 5-60 minutes that
        # finds the cache saves rewriting it (1.25x) less the read (~0.1x).
        saved = stats.mid_gap_input * 1.15
        extra = stats.cache_write * 0.75
        if stats.mid_gap_requests >= MIN_OBSERVATIONS and saved > extra:
            return "1h", (f"{stats.mid_gap_requests} pauses of 5–60 min would keep the cache; "
                          + "expected saving exceeds the cost of 1h writes")
        return "default", "No expected saving from a longer lifetime"
    return None


def effective(
    policy: CachePolicy, profile: str, capability: Capability, stats: CacheStats,
    model: str = "",
) -> dict[str, dict[str, object]]:
    """Every field of one profile: value in force, its source, support and reason."""
    chosen = resolve(policy, profile, model)
    found: dict[str, dict[str, object]] = {}
    for field, (value, source) in chosen.items():
        status, why = support(field, capability)
        reason = why
        if policy.auto and status in ("supported", "documented"):
            picked = auto_choice(field, capability, stats)
            if picked is not None:
                value, reason = picked
                source = "auto"
        found[field] = {"value": value, "source": source, "support": status, "reason": reason,
                        "launch": field in LAUNCH_FIELDS,
                        "applied": status in ("supported", "documented")
                        and value not in ("default", None, ())}
    return found


def launch_values(
    policy: CachePolicy, profile: str, capability: Capability, stats: CacheStats,
    model: str = "",
) -> dict[str, object]:
    """Only the launch-time values AConsole passes to the CLI: supported and not default."""
    return {field: item["value"]
            for field, item in effective(policy, profile, capability, stats, model).items()
            if item["launch"] and item["applied"] and item["value"] is not False}


