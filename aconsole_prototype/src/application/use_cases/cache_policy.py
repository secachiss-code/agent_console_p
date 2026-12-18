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
* ``unsupported``: no interface (Codex TTL, Claude warming).

«Авто» decides only the fields nobody set by hand: a manual value always wins
and is never rewritten. It enables what costs nothing (conditional reads) and
changes a paid setting only with at least ``MIN_OBSERVATIONS`` comparable
requests and a positive expected effect; it never turns warming on.
Launch-time fields apply at the next launch of an agent.
"""

from __future__ import annotations

from application.use_cases.cache_launch_settings import claude_settings, opencode_settings
from application.use_cases.cache_policy_dto import CacheStats, Capability, PolicyError
from application.use_cases.cache_policy_rules import check_window, parse_version
from application.use_cases.cache_policy_rules import validate as validate_levels
from contracts.cache_policy_dto import POLICY_VERSION, CachePolicy, CacheValues

__all__ = ["POLICY_VERSION", "CachePolicy", "CacheStats", "CacheValues", "Capability",
           "PolicyError", "claude_settings", "opencode_settings", "parse_version", "validate"]

MIN_OBSERVATIONS = 10
CLAUDE_TTL_VERSION = (2, 1, 242)
LAUNCH_FIELDS = frozenset((
    "ttl", "claude_main_ttl", "claude_subagent_ttl", "opencode_cache_format", "warming_enabled",
    "warming_interval", "warming_duration", "warming_max_requests", "min_quota_remaining"))
_WARMING = ("opencode_cache_format", "warming_enabled", "warming_interval", "warming_duration",
            "warming_max_requests", "min_quota_remaining", "ttl")

DEFAULTS = CacheValues(
    conditional_reads=False, ttl="default", claude_main_ttl="default",
    claude_subagent_ttl="default", opencode_cache_format="default", warming_enabled=False,
    warming_interval="auto", warming_duration="30m", warming_max_requests=7,
    min_quota_remaining=20)


def support(field: str, capability: Capability) -> tuple[str, str]:
    """``(status, reason)`` of one field for the CLI of a profile."""
    kind = capability.kind
    if field == "conditional_reads":
        return "supported", "AConsole forms these answers itself"
    if field in ("claude_main_ttl", "claude_subagent_ttl"):
        if kind != "claude":
            return "unsupported", "Only Claude Code has these settings"
        if capability.version is None:
            return "unknown", "The version of Claude Code could not be read"
        if capability.version < CLAUDE_TTL_VERSION:
            return "unsupported", "Claude Code 2.1.242 or newer is needed"
        return "supported", f"promptCacheTtl of Claude Code {capability.version_text}"
    if field in _WARMING:
        if kind == "opencode":
            if field == "min_quota_remaining":
                return "supported", "AConsole leaves warming out of a launch below this quota"
            if field == "warming_max_requests":
                return "supported", "AConsole shortens the warming window to this many intervals"
            return "documented", "OpenCode settings at launch; the effect is not yet measured"
        if field == "ttl" and kind == "claude":
            return "unsupported", "Claude Code takes claude_main_ttl and claude_subagent_ttl"
        return "unsupported", "This CLI offers no such setting"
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
    if field == "conditional_reads":
        return True, "Free: an unchanged answer is not sent again"
    if field == "warming_enabled":
        return False, "Warming costs requests; «Авто» does not turn it on"
    if field == "claude_main_ttl" and capability.kind == "claude":
        if stats.requests < MIN_OBSERVATIONS:
            return "default", f"Fewer than {MIN_OBSERVATIONS} observed requests"
        if stats.write_1h * 2 >= stats.cache_write > 0:
            return "default", "Claude Code already writes the cache for 1 hour"
        # A 1h write costs 2x input instead of 1.25x on every write; a request after a
        # pause of 5-60 minutes that had to rewrite the cache would read it instead
        # (1.25x less ~0.1x) if the entry had lived an hour.
        saved = stats.mid_gap_write * 1.15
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
        manual = source != "default" and value != "default"
        if policy.auto and not manual and status in ("supported", "documented"):
            picked = auto_choice(field, capability, stats)
            if picked is not None:
                value, reason = picked
                source = "auto"
        found[field] = {"value": value, "source": source, "support": status, "reason": reason,
                        "launch": field in LAUNCH_FIELDS,
                        "applied": status in ("supported", "documented")
                        and source != "default" and value not in ("default", None, ())}
    return found


def launch_values(
    policy: CachePolicy, profile: str, capability: Capability, stats: CacheStats,
    model: str = "",
) -> dict[str, object]:
    """Only the launch-time values AConsole passes to the CLI: supported and set by a person
    or «Авто». Warming that is on brings its whole window, defaults included."""
    found = effective(policy, profile, capability, stats, model)
    values = {field: item["value"] for field, item in found.items()
              if item["launch"] and item["applied"] and item["value"] is not False}
    if values.get("warming_enabled") is True:
        for field in ("warming_interval", "warming_duration", "warming_max_requests",
                      "min_quota_remaining"):
            _ = values.setdefault(field, found[field]["value"])
    return values


def validate(policy: CachePolicy) -> CachePolicy:
    """Every level in range, and every combination of levels gives a warming window that
    holds at least one interval (an interval set for a profile, a window for the project)."""
    _ = validate_levels(policy)
    for profile in ("", *policy.profiles):
        for model in ("", *policy.models):
            chosen = resolve(policy, profile, model)
            interval, duration = chosen["warming_interval"][0], chosen["warming_duration"][0]
            check_window(interval if isinstance(interval, str) else None,
                         duration if isinstance(duration, str) else None)
    return policy


def quota_allows(windows: list[dict[str, object]], profile: str, values: dict[str, object]) -> bool:
    """Whether every known active window of the profile leaves ``min_quota_remaining``."""
    floor = values.get("min_quota_remaining")
    limit = floor if isinstance(floor, int) and not isinstance(floor, bool) else 0
    for window in windows:
        used = window.get("used_percent")
        if window.get("profile_id") == profile and isinstance(used, (int, float)) \
                and 100 - used < limit:
            return False
    return True

