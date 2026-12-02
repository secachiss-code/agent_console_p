"""Choose an available model profile for a node level and current quota.

K07 turns the configured profile list into one routing decision. Profiles keep
their configured order; the first profile that serves the node level, is
available, and satisfies its declared capabilities wins. When the current
quota verdict is critical, the primary profile is not reused: the policy's
fallback provider is selected, or another configured fallback, or the decision
is a pause that must be returned before any PTY or provider launch.

``RoutingDecision`` also carries the session id and one cursor per provider,
copied from the configuration so a later delta read can advance one provider
without moving the cursor of another.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import final

from application.use_cases.route_model_profile_dto import (
    ModelProfile,
    NodeLevel,
    ProviderCursor,
    RoutingDecision,
)
from application.use_cases.route_model_profile_support import freeze_cursors, text
from domain.enums.domain_enums import QuotaSeverity
from domain.policies.pace_verdict import PaceVerdict

_CRITICAL = QuotaSeverity.CRITICAL.value


@final
class RouteModelProfile:
    """Application boundary object for K07."""

    def choose(
        self,
        level: NodeLevel,
        verdict: PaceVerdict,
        profiles: tuple[ModelProfile, ...],
    ) -> RoutingDecision:
        """Select one profile for ``level`` under the current quota ``verdict``."""
        return choose(level, verdict, profiles)


def choose(
    level: NodeLevel,
    verdict: PaceVerdict,
    profiles: tuple[ModelProfile, ...],
) -> RoutingDecision:
    """Return the first usable configured profile, or a pause before launch.

    A critical verdict reroutes to the fallback provider named by the quota
    policy. If that provider is not configured, another profile marked as a
    fallback may be used. If no fallback is usable the result is a pause; the
    primary profile is never started after a critical quota result.
    """
    safe_level = NodeLevel.coerce(level)
    ordered = tuple(profiles)
    cursors = _collect_cursors(ordered)
    severity = _severity(verdict)
    usable = tuple(
        profile
        for profile in ordered
        if safe_level in profile.levels
        and profile.available
        and profile.required_capabilities.issubset(profile.capabilities)
    )

    if severity == _CRITICAL:
        if not verdict.should_reroute:
            return _pause(
                ordered,
                cursors,
                reason="pause: critical quota does not allow a reroute",
            )
        fallback_provider = text(verdict.fallback_provider)
        selected = _first_fallback(usable, fallback_provider)
        if selected is None:
            return _pause(
                ordered,
                cursors,
                reason=f"pause: no available fallback for {safe_level.name}",
            )
        return _decision(
            selected,
            ordered,
            cursors,
            reason=(
                f"fallback {selected.provider_id} selected for "
                f"{safe_level.name} under critical quota"
            ),
        )

    if not usable:
        return _pause(
            ordered,
            cursors,
            reason=f"pause: no available profile for {safe_level.name}",
        )

    selected = usable[0]
    return _decision(
        selected,
        ordered,
        cursors,
        reason=(f"{selected.provider_id} selected for {safe_level.name} under {severity} quota"),
    )


def _decision(
    profile: ModelProfile,
    ordered: tuple[ModelProfile, ...],
    cursors: Mapping[str, str],
    *,
    reason: str,
) -> RoutingDecision:
    return RoutingDecision(
        profile=profile,
        reason=reason,
        paused=False,
        session_id=_session_id(ordered, profile),
        provider_cursors=cursors,
    )


def _pause(
    ordered: tuple[ModelProfile, ...],
    cursors: Mapping[str, str],
    *,
    reason: str,
) -> RoutingDecision:
    return RoutingDecision(
        profile=None,
        reason=reason,
        paused=True,
        session_id=_session_id(ordered, None),
        provider_cursors=cursors,
    )


def _first_fallback(
    usable: tuple[ModelProfile, ...],
    provider_id: str | None,
) -> ModelProfile | None:
    if provider_id is not None:
        wanted = provider_id.casefold()
        for profile in usable:
            if profile.provider_id.casefold() == wanted:
                return profile
    for profile in usable:
        if profile.is_fallback:
            return profile
    return None


def _session_id(
    ordered: tuple[ModelProfile, ...],
    selected: ModelProfile | None,
) -> str | None:
    if selected is not None and selected.session_id is not None:
        return selected.session_id
    for profile in ordered:
        if profile.session_id is not None:
            return profile.session_id
    return None


def _collect_cursors(ordered: tuple[ModelProfile, ...]) -> Mapping[str, str]:
    cursors: dict[str, str] = {}
    for profile in ordered:
        for provider, cursor in profile.provider_cursors.items():
            if provider not in cursors:
                cursors[provider] = cursor
    return freeze_cursors(cursors)


def _severity(verdict: PaceVerdict) -> str:
    return _severity_text(verdict.severity)


def _severity_text(severity: object) -> str:
    if isinstance(severity, QuotaSeverity):
        return severity.value
    if isinstance(severity, str):
        return severity.casefold()
    return ""


__all__ = [
    "ModelProfile",
    "NodeLevel",
    "PaceVerdict",
    "ProviderCursor",
    "QuotaSeverity",
    "RouteModelProfile",
    "RoutingDecision",
    "choose",
]
