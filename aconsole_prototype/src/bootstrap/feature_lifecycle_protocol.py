"""The factory contract used by the E2 feature lifecycle."""

from __future__ import annotations

from typing import Protocol

from bootstrap.feature_lifecycle_dto import FeatureHandle
from domain.entities.work_session import WorkSession


class FeatureFactory(Protocol):
    """Start one capability and release whatever it created."""

    async def start(self, session: WorkSession) -> FeatureHandle: ...

    async def stop(self, session_id: str) -> None: ...


__all__ = ["FeatureFactory"]
