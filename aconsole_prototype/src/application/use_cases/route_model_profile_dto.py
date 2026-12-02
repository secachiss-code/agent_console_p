"""Types carried by the K07 model-profile routing decision."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

from application.use_cases.route_model_profile_support import (
    ALL_LEVELS,
    capability_set,
    freeze_cursors,
    level_set,
    text,
    truth,
)
from domain.enums.domain_enums import NodeLevel

_EMPTY_CURSORS = freeze_cursors(None)


class ProviderCursor(NamedTuple):
    """A cursor position for exactly one provider."""

    provider_id: str
    cursor: str


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """One configured provider profile that can serve one or more levels.

    ``capabilities`` is the set the profile advertises and
    ``required_capabilities`` is the set the configuration requires it to
    provide. A profile whose advertised set misses a required capability is
    incompatible and is skipped before launch. ``provider_cursors`` is keyed
    by provider id so two providers in one session keep separate positions.
    """

    profile_id: str
    provider_id: str = ""
    levels: frozenset[NodeLevel] = ALL_LEVELS
    available: bool = True
    capabilities: frozenset[str] = frozenset()
    required_capabilities: frozenset[str] = frozenset()
    fallback: bool = False
    session_id: str | None = None
    provider_cursors: Mapping[str, str] = _EMPTY_CURSORS

    def __post_init__(self) -> None:
        provider_id = text(self.provider_id) or ""
        profile_id = text(self.profile_id) or provider_id
        if not profile_id:
            raise ValueError("a model profile needs a profile or provider id")
        if not provider_id:
            provider_id = profile_id
        object.__setattr__(self, "profile_id", profile_id)
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "levels", level_set(self.levels))
        object.__setattr__(self, "available", truth(self.available, default=True))
        object.__setattr__(self, "capabilities", capability_set(self.capabilities))
        object.__setattr__(
            self,
            "required_capabilities",
            capability_set(self.required_capabilities),
        )
        object.__setattr__(self, "fallback", truth(self.fallback, default=False))
        object.__setattr__(self, "session_id", text(self.session_id))
        object.__setattr__(
            self,
            "provider_cursors",
            freeze_cursors(self.provider_cursors),
        )

    @property
    def id(self) -> str:
        """Alias used by callers that call the profile key ``id``."""
        return self.profile_id

    @property
    def provider(self) -> str:
        """Alias for the provider id."""
        return self.provider_id

    @property
    def is_fallback(self) -> bool:
        """Whether the configuration marks this profile as a fallback."""
        return self.fallback

    @property
    def cursors(self) -> Mapping[str, str]:
        """Alias for the per-provider cursors."""
        return self.provider_cursors


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    """The selected profile, or an explicit pause before any launch."""

    profile: ModelProfile | None
    reason: str
    paused: bool = False
    session_id: str | None = None
    provider_cursors: Mapping[str, str] = _EMPTY_CURSORS

    def __post_init__(self) -> None:
        paused = self.paused or self.profile is None
        object.__setattr__(self, "paused", paused)
        object.__setattr__(self, "session_id", text(self.session_id))
        object.__setattr__(
            self,
            "provider_cursors",
            freeze_cursors(self.provider_cursors),
        )

    @property
    def selected(self) -> ModelProfile | None:
        """The chosen profile, or ``None`` for a pause."""
        return self.profile

    @property
    def is_paused(self) -> bool:
        """Whether the caller must stop before launch."""
        return self.paused

    @property
    def profile_id(self) -> str | None:
        """The chosen profile id, or ``None`` for a pause."""
        return None if self.profile is None else self.profile.profile_id

    @property
    def provider_id(self) -> str | None:
        """The chosen provider id, or ``None`` for a pause."""
        return None if self.profile is None else self.profile.provider_id

    @property
    def cursors(self) -> Mapping[str, str]:
        """Alias for the separate provider cursors."""
        return self.provider_cursors

    def cursor_for(self, provider_id: str) -> str | None:
        """Return only the cursor owned by ``provider_id``."""
        return self.provider_cursors.get(provider_id)


__all__ = [
    "ModelProfile",
    "NodeLevel",
    "ProviderCursor",
    "RoutingDecision",
]
