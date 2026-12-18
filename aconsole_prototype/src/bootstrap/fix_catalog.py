"""Registered CLI profiles and the models each can use, read from the CLI itself.

A list is kept for ten minutes per profile; an answer for another profile
never replaces it, and a refresh is asked for explicitly.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import final

from bootstrap.settings_lease import SettingsLease
from contracts.fix_batch_dto import FixModel, FixModels, FixProfile, FixProfiles
from infrastructure.agents.approval_hook_launch import agent_kind
from infrastructure.agents.cli_models import list_models
from infrastructure.persistence.local_workspace import list_profiles
from infrastructure.persistence.terminal_profile_store import profile_executable
from infrastructure.pty.local_pty_launch import local_path

_KEEP_S = 600.0


@final
class FixCatalog:
    def __init__(self, settings: SettingsLease) -> None:
        self._settings = settings
        self._models: dict[str, tuple[float, FixModels]] = {}

    def profiles(self) -> FixProfiles:
        found: list[FixProfile] = []
        for profile in list_profiles(self._settings.connection):
            executable = self._executable(profile)
            kind = agent_kind(executable, profile) if executable else None
            found.append(FixProfile(profile_id=profile, kind=kind or "",
                                    found=executable is not None and executable.is_file()))
        return FixProfiles(items=tuple(found))

    async def models(self, profile: str, cwd: Path, *, refresh: bool) -> FixModels:
        known = self._models.get(profile)
        if known is not None and not refresh and time.monotonic() - known[0] < _KEEP_S:
            return known[1]
        executable = self._executable(profile)
        kind = agent_kind(executable, profile) if executable else None
        if executable is None or kind is None:
            return FixModels(profile_id=profile, kind=kind or "", state="no_cli",
                             reason="Профиль не зарегистрирован или его CLI неизвестен")
        catalog = await list_models(kind, executable, cwd)
        answer = FixModels(
            profile_id=profile, kind=kind, state=catalog.state, reason=catalog.reason,
            fetched_at_ms=time.time_ns() // 1_000_000, items=tuple(
                FixModel(model_id=model.model_id, title=model.title, provider=model.provider,
                         default=model.default) for model in catalog.models))
        if catalog.state in ("ok", "aliases", "empty", "no_provider"):
            self._models[profile] = (time.monotonic(), answer)
        return answer

    def known(self, profile: str, model: str) -> bool | None:
        """Whether a fresh list names ``model``; ``None`` when there is no list to ask."""
        found = self._models.get(profile)
        if not model or found is None or found[1].state != "ok":
            return None
        return any(item.model_id == model for item in found[1].items)

    def _executable(self, profile: str) -> Path | None:
        found = profile_executable(self._settings.connection, profile)
        return None if found is None else local_path(found)
