"""The caching policy in use: what settings show, what a launch passes, what is pending.

The policy is read from the daemon settings at every call, so a change in the
settings reaches the next answer of a running agent at once (conditional
reads, the local cache) and the next launch for launch-time fields. A launch
remembers the values it started with under a token of its own; only that
launch's end forgets them, so a quick relaunch is not hidden by the old exit.
A session that runs with other launch-time values is reported as needing a new
launch. Warming is left out of a launch when a known subscription window of
the profile has less than ``min_quota_remaining`` left.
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
    quota_allows,
    resolve,
)
from bootstrap.settings_lease import SettingsLease
from infrastructure.agents.cli_capabilities import capability
from infrastructure.persistence.cache_db import CacheDb
from infrastructure.persistence.cache_diagnostics_store import cache_stats
from infrastructure.persistence.cache_policy_store import read_policy
from infrastructure.persistence.local_workspace import list_profiles
from infrastructure.persistence.quota_snapshot_store import quota_report
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.terminal_profile_store import profile_executable

_launched: dict[tuple[str, str], tuple[object, str, dict[str, object]]] = {}
"""``(project, session) -> (launch token, profile, launch values)`` of the agents that run now."""


def policy(settings: SettingsLease, project: str) -> CachePolicy:
    return read_policy(settings.connection, project)


def apply_local(cache: CacheDb, chosen: CachePolicy) -> None:
    """Size and lifetime of the project's temporary cache, on its owner thread."""
    _ = cache.configure(chosen.local_capacity_mib << 20, chosen.local_ttl_s)


def conditional_reads(settings: SettingsLease, project: str, profile: str) -> bool:
    """The profile's value, else the project's; «Авто» decides only when neither is set."""
    chosen = policy(settings, project)
    value, source = resolve(chosen, profile)["conditional_reads"]
    if source == "default" and chosen.auto:
        return True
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
    profiles = list_profiles(settings.connection)
    # Versions are read at once, each cached by path and mtime, at most 5 s each.
    able_all = await asyncio.gather(*(profile_capability(settings, name) for name in profiles))
    windows = quota_report(settings.connection)
    for profile, able in zip(profiles, able_all, strict=True):
        seen = await stats(reads, project, able.kind)
        values = effective(chosen, profile, able, seen)
        now = _gated(launch_values(chosen, profile, able, seen), windows, profile)
        running = [session for (owner, session), (_, used, started) in _launched.items()
                   if owner == project and used == profile and started != now]
        found.append({"profile": profile, "kind": able.kind, "version": able.version_text,
                      "values": values, "pending_restart": sorted(running)})
    return found


async def launch_settings(
    settings: SettingsLease, reads: SqliteReadPool, project: str, session: str, profile: str,
    executable: Path, token: object,
) -> tuple[dict[str, object], dict[str, object]]:
    """``(claude settings keys, opencode config keys)`` for one launch, remembered as running
    under ``token`` until ``ended`` names the same token."""
    chosen = policy(settings, project)
    if not chosen.auto and not _launch_changes(chosen, profile):
        # Nothing to pass: the CLI keeps its own behaviour and is not asked for its version.
        _launched[project, session] = (token, profile, {})
        return {}, {}
    able = await capability(executable, profile)
    windows = quota_report(settings.connection)
    values = _gated(launch_values(chosen, profile, able,
                                  await stats(reads, project, able.kind)), windows, profile)
    _launched[project, session] = (token, profile, values)
    opencode: dict[str, object] = {}
    if able.kind == "opencode":
        opencode = opencode_settings(values, "")
        for model in chosen.models:
            per_model = _gated(launch_values(chosen, profile, able, CacheStats(), model),
                               windows, profile)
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


def _gated(
    values: dict[str, object], windows: list[dict[str, object]], profile: str,
) -> dict[str, object]:
    """Launch values without warming when the profile's known quota is below the floor."""
    if values.get("warming_enabled") is True and not quota_allows(windows, profile, values):
        return {key: value for key, value in values.items() if key != "warming_enabled"}
    return values


def ended(project: str, session: str, token: object) -> None:
    """Forget the launch named by ``token``; a newer launch of the session stays."""
    entry = _launched.get((project, session))
    if entry is not None and entry[0] is token:
        del _launched[project, session]
