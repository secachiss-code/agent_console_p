"""Refuse a hook-required profile before its PTY when Ingest is unavailable."""

from __future__ import annotations

from collections.abc import Mapping

from bootstrap.feature_registry import features
from bootstrap.ingest_dto import FeatureStatus
from bootstrap.ingest_enums import INGEST_FEATURE, FeatureState, HookPolicy
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_REQUIRED_POLICIES = frozenset(("required", "hook", "hooks", "hook-required"))


def profile_requires_hooks(profile: object | None) -> bool:
    """Read hook policy from the small profile shapes P13 may pass."""
    if profile is None:
        return False
    policy = _field(profile, "hook_policy")
    if policy is None:
        policy = _field(profile, "approval_mode")
    if isinstance(policy, HookPolicy):
        if policy is HookPolicy.REQUIRED:
            return True
    elif isinstance(policy, str) and policy.casefold() in _REQUIRED_POLICIES:
        return True
    for name in ("hooks_required", "requires_hooks"):
        value = _field(profile, name)
        if isinstance(value, bool) and value:
            return True
    return False


def profile_can_launch(
    profile: object | None = None,
    *,
    hooks_required: bool | None = None,
    status: FeatureStatus | None = None,
) -> bool:
    """Return whether a profile may allocate a PTY under the current status."""
    required = profile_requires_hooks(profile) if hooks_required is None else hooks_required
    if not required:
        return True
    current = features.status(INGEST_FEATURE) if status is None else status
    return current.available


def ensure_profile_can_launch(
    profile: object | None = None,
    *,
    hooks_required: bool | None = None,
    status: FeatureStatus | None = None,
) -> None:
    """Refuse a hook-required profile before PTY when Ingest is unavailable."""
    if profile_can_launch(profile, hooks_required=hooks_required, status=status):
        return
    current = features.status(INGEST_FEATURE) if status is None else status
    name = _profile_name(profile)
    reason = current.reason or "ingest_unavailable"
    message = current.message or "Ingest is unavailable"
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message=(f"Profile '{name}' requires Ingest hooks but Ingest is {current.state.value}"),
        retryable=current.state is FeatureState.STARTING,
        hint="Wait for Ingest to become available or choose a native-only profile",
        details={
            "check": "ingest",
            "feature": INGEST_FEATURE,
            "reason": reason,
            "feature_message": message,
            "profile": name,
        },
    )


def _field(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        mapping: Mapping[object, object] = value  # pyright: ignore[reportUnknownVariableType]
        return mapping.get(name)
    return getattr(value, name, None)


def _profile_name(profile: object | None) -> str:
    value = _field(profile, "name")
    if isinstance(value, str) and value:
        return value
    return "profile"


__all__ = [
    "ensure_profile_can_launch",
    "profile_can_launch",
    "profile_requires_hooks",
]
