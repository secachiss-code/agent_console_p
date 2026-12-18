"""Allowed values of the caching policy, their check, durations and CLI versions."""

from __future__ import annotations

import re

from application.use_cases.cache_policy_dto import PolicyError
from contracts.cache_policy_dto import CachePolicy, CacheValues

TTLS = ("default", "5m", "1h", "30m", "12h", "24h")
CLAUDE_TTLS = ("default", "5m", "1h")
CACHE_FORMATS = ("default", "anthropic", "alibaba")
CAPACITIES_MIB = (8, 16, 32, 64)
MAX_OVERRIDES = 64
_DURATION = re.compile(r"^[1-9][0-9]{0,4}(s|m|h)$")


def validate(policy: CachePolicy) -> CachePolicy:
    """Raise ``PolicyError`` with the first value that is out of range."""
    if policy.local_capacity_mib not in CAPACITIES_MIB:
        raise PolicyError("local_capacity_mib must be 8, 16, 32 or 64")
    if policy.local_ttl_s != 0 and not 60 <= policy.local_ttl_s <= 86_400:
        raise PolicyError("local_ttl_s must be 0 or between 60 and 86400")
    if len(policy.profiles) > MAX_OVERRIDES or len(policy.models) > MAX_OVERRIDES:
        raise PolicyError(f"at most {MAX_OVERRIDES} profile and {MAX_OVERRIDES} model overrides")
    for model in policy.models:
        provider, _, name = model.partition("/")
        if not provider or not name:
            raise PolicyError("a model override is named provider/model, as OpenCode names it")
    for name, values in (("defaults", policy.defaults), *policy.profiles.items(),
                         *policy.models.items()):
        if not name or len(name) > 256:
            raise PolicyError("an override needs a name of at most 256 characters")
        _check_values(values)
    return policy


def _check_values(values: CacheValues) -> None:
    choices = (("ttl", TTLS), ("claude_main_ttl", CLAUDE_TTLS),
               ("claude_subagent_ttl", CLAUDE_TTLS), ("opencode_cache_format", CACHE_FORMATS))
    for field, allowed in choices:
        value: object = getattr(values, field)  # pyright: ignore[reportAny]
        if value is not None and value not in allowed:
            raise PolicyError(f"{field} must be one of {', '.join(allowed)}")
    if values.warming_interval not in (None, "auto") and not _duration(values.warming_interval):
        raise PolicyError("warming_interval must be auto or a duration like 4m")
    if values.warming_duration is not None and not _duration(values.warming_duration):
        raise PolicyError("warming_duration must be a duration like 30m")
    check_window(values.warming_interval, values.warming_duration)
    for field, top in (("warming_max_requests", 100), ("min_quota_remaining", 100)):
        number: object = getattr(values, field)  # pyright: ignore[reportAny]
        if isinstance(number, int) and not 0 <= number <= top:
            raise PolicyError(f"{field} must be between 0 and {top}")


def check_window(interval_text: str | None, duration_text: str | None) -> None:
    """The warming window must hold at least one interval."""
    interval = seconds(interval_text or "")
    length = seconds(duration_text or "")
    if interval and length and length <= interval:
        raise PolicyError("warming_duration must be longer than warming_interval")


def _duration(text: str | None) -> bool:
    return bool(text) and _DURATION.match(text or "") is not None


def seconds(text: str) -> int:
    """A duration like ``4m`` in seconds; 0 for ``auto`` or nothing."""
    if not _duration(text):
        return 0
    return int(text[:-1]) * {"s": 1, "m": 60, "h": 3600}[text[-1]]


def parse_version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(part) for part in match.groups()) if match else None
