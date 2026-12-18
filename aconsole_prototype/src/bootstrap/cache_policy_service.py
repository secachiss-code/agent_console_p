"""The caching policy in use: what settings show, what a launch passes, what is pending.

The policy is read from the daemon settings at every call, so a change in the
settings reaches the next answer of a running agent at once (conditional
reads, the local cache) and the next launch for launch-time fields. A launch
remembers the revision it started with; a session that runs with an older
revision of launch-time values is reported as needing a new launch.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from application.use_cases.cache_policy import (
    LAUNCH_FIELDS,
    CachePolicy,
    CacheStats,
    Capability,
    claude_settings,
    effective,
    launch_values,
    opencode_settings,
    resolve,
)
from bootstrap.settings_lease import SettingsLease
from infrastructure.agents.cli_capabilities import capability
from infrastructure.persistence.cache_db import CacheDb
from infrastructure.persistence.cache_diagnostics_store import cache_stats
from infrastructure.persistence.cache_policy_store import read_policy
from infrastructure.persistence.local_workspace import list_profiles
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.terminal_profile_store import profile_executable

_launched: dict[tuple[str, str], tuple[str, dict[str, object]]] = {}
"""``(project, session) -> (profile, launch values)`` of the agents that run now."""


def policy(settings: SettingsLease, project: str) -> CachePolicy:
    return read_policy(settings.connection, project)


def apply_local(cache: CacheDb, chosen: CachePolicy) -> None:
    """Size and lifetime of the project's temporary cache, on its owner thread."""
    _ = cache.configure(chosen.local_capacity_mib << 20, chosen.local_ttl_s)


def conditional_reads(settings: SettingsLease, project: str, profile: str) -> bool:
    chosen = policy(settings, project)
    if chosen.auto:
        return True
    value, _ = resolve(chosen, profile)["conditional_reads"]
    return value is True


async def profile_capability(settings: SettingsLease, profile: str) -> Capability:
    executable = profile_executable(settings.connection, profile)
    return await capability(executable, profile)


async def stats(reads: SqliteReadPool, project: str, kind: str) -> CacheStats:
    def read() -> CacheStats:
        with reads.connection() as connection:
            return cache_stats(connection, project, kind)

    return await asyncio.to_thread(read) if kind else CacheStats()


async def profiles_view(
    settings: SettingsLease, reads: SqliteReadPool, project: str,
) -> list[dict[str, object]]:
    """Every registered profile with its CLI, version and the values in force."""
    chosen = policy(settings, project)
    found: list[dict[str, object]] = []
    for profile in list_profiles(settings.connection):
        able = await profile_capability(settings, profile)
        values = effective(chosen, profile, able, await stats(reads, project, able.kind))
        now = {field: item["value"] for field, item in values.items()
               if item["launch"] and item["applied"] and item["value"] is not False}
        running = [session for (owner, session), (used, started) in _launched.items()
                   if owner == project and used == profile and started != now]
        found.append({"profile": profile, "kind": able.kind, "version": able.version_text,
                      "values": values, "pending_restart": sorted(running)})
    return found


async def launch_settings(
    settings: SettingsLease, reads: SqliteReadPool, project: str, session: str, profile: str,
    executable: Path,
) -> tuple[dict[str, object], dict[str, object]]:
    """``(claude settings keys, opencode config keys)`` for one launch, remembered as running."""
    chosen = policy(settings, project)
    if not chosen.auto and not _launch_changes(chosen, profile):
        # Nothing to pass: the CLI keeps its own behaviour and is not asked for its version.
        _launched[project, session] = (profile, {})
        return {}, {}
    able = await capability(executable, profile)
    values = launch_values(chosen, profile, able, await stats(reads, project, able.kind))
    _launched[project, session] = (profile, values)
    opencode: dict[str, object] = {}
    if able.kind == "opencode":
        opencode = opencode_settings(values, "")
        for model in chosen.models:
            per_model = launch_values(chosen, profile, able, CacheStats(), model)
            extra = opencode_settings(per_model, model).get("providers")
            if isinstance(extra, dict):
                merged = opencode.setdefault("providers", {})
                if isinstance(merged, dict):
                    merged.update(extra)  # pyright: ignore[reportUnknownMemberType]
    return (claude_settings(values) if able.kind == "claude" else {}), opencode


def _launch_changes(chosen: CachePolicy, profile: str) -> bool:
    """Whether any launch-time value of the profile or of a model differs from the default."""
    models = ("", *chosen.models)
    return any(
        value not in ("default", None, (), False)
        for model in models
        for field, (value, source) in resolve(chosen, profile, model).items()
        if field in LAUNCH_FIELDS and source != "default")


def ended(project: str, session: str) -> None:
    _ = _launched.pop((project, session), None)
