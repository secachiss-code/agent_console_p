"""Stable names used by the optional Ingest lifecycle."""

from __future__ import annotations

from enum import StrEnum

INGEST_FEATURE = "ingest"


class FeatureState(StrEnum):
    """Lifecycle state published for one optional daemon feature."""

    STOPPED = "stopped"
    STARTING = "starting"
    READY = "ready"
    UNAVAILABLE = "unavailable"


class HookPolicy(StrEnum):
    """How an agent profile obtains approval decisions."""

    NATIVE = "native"
    OPTIONAL = "optional"
    REQUIRED = "required"


__all__ = ["FeatureState", "HookPolicy", "INGEST_FEATURE"]
