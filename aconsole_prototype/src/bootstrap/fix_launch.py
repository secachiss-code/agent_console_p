"""What the project's caching policy gives one model run of a fix, and its local cache.

Every batch has its own usage session ``fix:<batch>``: the policy registers
each run under a token of its own, so a late end of an old run never forgets a
newer one. Warming is left out: a fix run ends, and nothing should keep paying
for a cache that no later run of the same history will read.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard, final

from bootstrap.context_economy import ContextEconomy
from infrastructure.agents.headless_fix import AgentLaunch
from infrastructure.persistence.cache_db import CacheDb

_MODULE_TTL_KEY = "fix-module/1"


def usage_session(batch_id: str) -> str:
    return f"fix:{batch_id}"


@final
class FixLaunches:
    """``economy`` makes the context economy of one usage session."""

    def __init__(self, economy: Callable[[str], ContextEconomy | None]) -> None:
        self._economy = economy
        self._open: dict[str, ContextEconomy] = {}
        self.hits = 0
        self.misses = 0

    async def prepare(
        self, batch_id: str, profile: str, executable: Path, model: str,
    ) -> tuple[AgentLaunch, str, object]:
        """The launch keys, the policy in words, and the token that ends this run."""
        economy = self._open.get(batch_id) or self._economy(usage_session(batch_id))
        if economy is None:
            return AgentLaunch({}, {}), "Политика кэширования недоступна", object()
        self._open[batch_id] = economy
        claude, opencode = await economy.launch(profile, executable, model)
        opencode = _without_warming(opencode)
        return AgentLaunch(claude, opencode), _words(claude, opencode), economy.token

    def ended(self, batch_id: str, token: object) -> None:
        economy = self._open.get(batch_id)
        if economy is not None:
            economy.ended(token)

    def cached(self, batch_id: str, key: str, build: Callable[[], str]) -> str:
        """A prompt section from the project's local cache, built and kept on a miss."""
        economy = self._open.get(batch_id) or self._economy(usage_session(batch_id))
        cache: CacheDb | None = economy.cache if economy is not None else None
        name = f"{_MODULE_TTL_KEY}:{key}"
        found = cache.get(name) if cache is not None else None
        if found is not None:
            self.hits += 1
            return found.decode("utf-8")
        self.misses += 1
        text = build()
        if cache is not None:
            _ = cache.put(name, text.encode("utf-8"))
        return text


def _without_warming(config: dict[str, object]) -> dict[str, object]:
    found = {key: value for key, value in config.items() if key != "warming"}
    providers = found.get("providers")
    if _is_dict(providers):
        found["providers"] = {name: _strip(value) for name, value in providers.items()}
    return found


def _strip(value: object) -> object:
    if _is_dict(value):
        return {key: _strip(item) for key, item in value.items() if key != "warming"}
    return value


def _words(claude: dict[str, object], opencode: dict[str, object]) -> str:
    keys = sorted(claude) + sorted(_flat(opencode))
    if not keys:
        return "По настройкам проекта: запуск без изменений, кэш по умолчанию CLI"
    return "По настройкам проекта: " + ", ".join(keys)


def _flat(config: object, prefix: str = "") -> list[str]:
    if not _is_dict(config):
        return [prefix] if prefix else []
    found: list[str] = []
    for key, value in config.items():
        found.extend(_flat(value, f"{prefix}.{key}" if prefix else key))
    return found


def _is_dict(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)
