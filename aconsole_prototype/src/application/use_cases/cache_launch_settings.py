"""Launch-time values of the policy as the Claude settings and the OpenCode config want them."""

from __future__ import annotations

from application.use_cases.cache_policy_rules import seconds

_AUTO_INTERVAL_S = 240
"""OpenCode warms about every 4 minutes when it knows no cache lifetime."""


def claude_settings(values: dict[str, object]) -> dict[str, object]:
    """Keys of the ``--settings`` document of Claude Code."""
    found: dict[str, object] = {}
    if values.get("claude_main_ttl") in ("5m", "1h"):
        found["promptCacheTtl"] = values["claude_main_ttl"]
    if values.get("claude_subagent_ttl") in ("5m", "1h"):
        found["subagentPromptCacheTtl"] = values["claude_subagent_ttl"]
    return found


def warming_window(values: dict[str, object]) -> dict[str, str]:
    """``interval`` and ``duration`` of OpenCode warming, the window capped at
    ``warming_max_requests`` intervals (``auto`` counts 90% of a known TTL, else 4 minutes)."""
    interval = str(values.get("warming_interval") or "auto")
    duration_s = seconds(str(values.get("warming_duration") or "30m")) or 1800
    step = seconds(interval)
    if not step:
        ttl = seconds(str(values.get("ttl") or ""))
        step = ttl * 9 // 10 if ttl else _AUTO_INTERVAL_S
    limit = values.get("warming_max_requests")
    if isinstance(limit, int) and not isinstance(limit, bool) and limit >= 0:
        duration_s = min(duration_s, step * limit)
    return {"interval": interval if interval == "auto" else _words(seconds(interval)),
            "duration": _words(duration_s)}


def opencode_settings(values: dict[str, object], model: str) -> dict[str, object]:
    """Keys of the OpenCode config of the private server: warming and model cache settings.

    ``model`` is ``provider/model``; empty gives only the keys of the whole config.
    """
    found: dict[str, object] = {}
    window = warming_window(values)
    # A window of no interval (``warming_max_requests`` 0) is no warming at all.
    warming = values.get("warming_enabled") is True and window["duration"] != _words(0)
    if warming and not model:
        found["warming"] = window
    cache: dict[str, object] = {}
    if values.get("ttl") not in (None, "default"):
        cache["ttl"] = values["ttl"]
    if warming:
        cache["warming"] = True
    compatibility: dict[str, object] = {}
    if values.get("opencode_cache_format") not in (None, "default"):
        compatibility["cacheFormat"] = values["opencode_cache_format"]
    provider, _, name = model.partition("/")
    if (cache or compatibility) and provider and name:
        settings: dict[str, object] = {"cache": cache} if cache else {}
        entry: dict[str, object] = {"settings": settings} if settings else {}
        if compatibility:
            entry["compatibility"] = compatibility
        found["providers"] = {provider: {"models": {name: entry}}}
    return found


def _words(total: int) -> str:
    """A duration as the OpenCode documentation writes it: ``30 minutes``."""
    return f"{total // 60} minutes" if total % 60 == 0 else f"{total} seconds"
