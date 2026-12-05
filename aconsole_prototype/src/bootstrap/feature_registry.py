"""Publish optional feature states for health, snapshot, and launch guards.

The registry is deliberately small: one immutable status per feature, replaced
on every transition. A failed Ingest start stores a safe reason here, so a tab
opened after the refusal sees the same diagnostic as one already connected.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import final

from bootstrap.ingest_dto import FeatureStatus, SafeError
from bootstrap.ingest_enums import INGEST_FEATURE, FeatureState
from contracts.snapshot_dto import FeatureSnapshot


@final
class FeatureRegistry:
    """The current lifecycle state of each optional daemon feature."""

    def __init__(self, initial: Mapping[str, FeatureStatus] | None = None) -> None:
        self._statuses: dict[str, FeatureStatus] = dict(initial or {})

    def status(self, name: str) -> FeatureStatus:
        return self._statuses.get(name, FeatureStatus(name))

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._statuses))

    def mark_starting(self, name: str) -> FeatureStatus:
        return self._publish(name, FeatureState.STARTING)

    def mark_available(self, name: str) -> FeatureStatus:
        return self._publish(name, FeatureState.READY)

    def mark_stopped(
        self,
        name: str,
        reason: SafeError | str | None = None,
    ) -> FeatureStatus:
        error = None if reason is None else _safe(name, reason)
        return self._publish(name, FeatureState.STOPPED, error)

    def mark_unavailable(
        self,
        name: str,
        reason: SafeError | str,
        *,
        details: Mapping[str, object] | None = None,
    ) -> FeatureStatus:
        error = _safe(name, reason)
        if details is not None:
            error = SafeError(error.code, error.message, {**error.details, **details})
        return self._publish(name, FeatureState.UNAVAILABLE, error)

    def snapshot(self) -> dict[str, FeatureSnapshot]:
        """Return the diagnostics of every known feature for snapshots."""
        return {name: self._statuses[name].as_snapshot() for name in sorted(self._statuses)}

    def _publish(
        self,
        name: str,
        state: FeatureState,
        error: SafeError | None = None,
    ) -> FeatureStatus:
        status = FeatureStatus(
            name=name,
            state=state,
            reason=None if error is None else error.code,
            message=None if error is None else error.message,
            details={} if error is None else error.details,
        )
        self._statuses[name] = status
        return status


def _safe(name: str, reason: SafeError | str) -> SafeError:
    if isinstance(reason, SafeError):
        return reason
    return SafeError(f"{name}_unavailable", reason)


features = FeatureRegistry()
_ = features.mark_stopped(INGEST_FEATURE)


__all__ = ["FeatureRegistry", "features"]
