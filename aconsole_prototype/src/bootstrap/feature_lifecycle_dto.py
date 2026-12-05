"""The published handle of one session-owned E2 feature."""

from __future__ import annotations

from dataclasses import dataclass

from bootstrap.feature_lifecycle_enums import FeatureName


@dataclass(frozen=True, slots=True)
class FeatureHandle:
    """A resource that belongs to exactly one session and one capability."""

    session_id: str
    feature: FeatureName
    resource: object = None


__all__ = ["FeatureHandle"]
