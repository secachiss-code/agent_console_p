"""Launch-time values of the policy as the Claude settings and the OpenCode config want them."""

from __future__ import annotations


def claude_settings(values: dict[str, object]) -> dict[str, object]:
    """Keys of the ``--settings`` document of Claude Code."""
    found: dict[str, object] = {}
    if values.get("claude_main_ttl") in ("5m", "1h"):
        found["promptCacheTtl"] = values["claude_main_ttl"]
    if values.get("claude_subagent_ttl") in ("5m", "1h"):
        found["subagentPromptCacheTtl"] = values["claude_subagent_ttl"]
    return found


def opencode_settings(values: dict[str, object], model: str) -> dict[str, object]:
    """Keys of the OpenCode config of the private server: warming and model cache settings."""
    found: dict[str, object] = {}
    if values.get("warming_enabled") is True:
        found["warming"] = {"interval": values.get("warming_interval") or "auto",
                            "duration": values.get("warming_duration") or "30m"}
    cache: dict[str, object] = {}
    if values.get("ttl") not in (None, "default"):
        cache["ttl"] = values["ttl"]
    if values.get("warming_enabled") is True:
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
