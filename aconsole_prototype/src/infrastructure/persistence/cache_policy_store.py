"""The caching policy of each project in ``system_settings`` (key ``cache_policy:<project>``).

A save names the revision it was based on; another tab that saved in between
makes it fail instead of losing that change. A value that cannot be read (a
newer version, a damaged value) gives the defaults, so the daemon still starts;
a policy of a newer version is never overwritten. Fields of 0.2.27 that had no
effect are dropped on reading.
"""

from __future__ import annotations

import msgspec

from application.use_cases.cache_policy import POLICY_VERSION, CachePolicy, PolicyError, validate
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_PREFIX = "cache_policy:"
_DROPPED = frozenset(("diagnostic_detail", "experiment_budget_tokens"))
_DROPPED_VALUES = frozenset(("stable_context", "provider_cache_mode", "breakpoints",
                             "cache_key_policy", "cache_key", "warming_budget_tokens"))


class StalePolicy(PolicyError):
    """The policy changed since the revision the save was based on."""


def read_policy(settings: ProjectRegistryQuery, project: str) -> CachePolicy:
    raw = read_value(settings, _PREFIX + project)
    if raw is None:
        return CachePolicy()
    try:
        data: object = msgspec.json.decode(raw)  # pyright: ignore[reportAny]
        if not isinstance(data, dict) or data.get("version") != POLICY_VERSION:  # pyright: ignore[reportUnknownMemberType]
            return CachePolicy()
        return msgspec.convert(_without_dropped(data), CachePolicy)  # pyright: ignore[reportUnknownArgumentType]
    except (msgspec.DecodeError, msgspec.ValidationError):
        return CachePolicy()


def _newer(settings: ProjectRegistryQuery, project: str) -> bool:
    raw = read_value(settings, _PREFIX + project)
    try:
        data: object = msgspec.json.decode(raw) if raw is not None else None
    except msgspec.DecodeError:
        return False
    version = data.get("version") if isinstance(data, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return isinstance(version, int) and version > POLICY_VERSION


def _without_dropped(data: dict[str, object]) -> dict[str, object]:
    kept = {key: value for key, value in data.items() if key not in _DROPPED}
    for name in ("defaults",):
        if isinstance(kept.get(name), dict):
            kept[name] = _values(kept[name])
    for name in ("profiles", "models"):
        table = kept.get(name)
        if isinstance(table, dict):
            kept[name] = {key: _values(value) for key, value in table.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return kept


def _values(raw: object) -> object:
    if not isinstance(raw, dict):
        return raw
    return {key: value for key, value in raw.items() if key not in _DROPPED_VALUES}  # pyright: ignore[reportUnknownVariableType]


def save_policy(
    settings: ProjectRegistryQuery, project: str, policy: CachePolicy, expected_rev: int,
) -> CachePolicy:
    if _newer(settings, project):
        raise PolicyError("The caching settings were saved by a newer AConsole; not overwritten")
    current = read_policy(settings, project)
    if current.rev != expected_rev:
        raise StalePolicy("The caching settings were changed in another tab; read them again")
    saved = msgspec.structs.replace(validate(policy), rev=current.rev + 1,
                                    version=POLICY_VERSION)
    write_value(settings, _PREFIX + project, msgspec.json.encode(saved).decode())
    return saved
