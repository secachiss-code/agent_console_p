"""Open exactly the requested E2 feature for one confirmed session.

The lifecycle owns no process by itself. Every capability is a factory that
starts its own PTY, adapter, MCP router, or research provider. ``activate``
serializes calls per ``(session, feature)`` on the running loop: a concurrent
or repeated request receives the already published handle instead of starting
a second resource. Only the selected factory is called, so choosing PTY never
starts MCP or diagnostics.

A handle is published after the factory returns one bound to the same session
and feature. Any failure between the factory start and that publication closes
the partial resource first, then stores a safe unavailable reason; no
half-started process becomes visible. ``stop`` is idempotent and removes the
handle only after the factory has released it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import final

from bootstrap.feature_lifecycle_dto import FeatureHandle
from bootstrap.feature_lifecycle_enums import FeatureName
from bootstrap.feature_lifecycle_protocol import FeatureFactory
from bootstrap.feature_lifecycle_support import (
    Gates,
    confirmed_feature,
    confirmed_session,
    confirmed_session_id,
    discard_factory,
    feature_order,
    publish_unavailable,
    published_handle,
    unsupported_feature,
)
from bootstrap.feature_registry import FeatureRegistry
from bootstrap.feature_registry import features as default_features
from bootstrap.ingest_dto import FeatureStatus
from domain.entities.work_session import WorkSession

type _Key = tuple[str, FeatureName]
type _Factories = Mapping[FeatureName, FeatureFactory] | Mapping[str, FeatureFactory]


@final
class FeatureLifecycle:
    """Session-scoped owner of optional E2 capabilities and their factories."""

    def __init__(
        self,
        factories: _Factories,
        *,
        registry: FeatureRegistry | None = None,
    ) -> None:
        self._factories: dict[FeatureName, FeatureFactory] = {
            confirmed_feature(key): factory for key, factory in factories.items()
        }
        self._registry: FeatureRegistry = default_features if registry is None else registry
        self._gates: Gates = Gates()
        self._handles: dict[_Key, FeatureHandle] = {}

    @property
    def supplied_features(self) -> tuple[FeatureName, ...]:
        """The capabilities that have a factory in this lifecycle."""
        return tuple(sorted(self._factories, key=feature_order))

    def status(self, feature: FeatureName | str) -> FeatureStatus:
        """Return the published readiness of one supplied capability."""
        return self._registry.status(confirmed_feature(feature).value)

    async def activate(
        self,
        session: WorkSession,
        feature: FeatureName | str,
    ) -> FeatureHandle:
        """Start ``feature`` once for ``session`` or return its live handle."""
        session_id = confirmed_session(session)
        name = confirmed_feature(feature)
        factory = self._factories.get(name)
        if factory is None:
            raise unsupported_feature(name)
        key = (session_id, name)
        async with self._gates[key]:
            current = self._handles.get(key)
            if current is not None:
                return current
            _ = self._registry.mark_starting(name.value)
            try:
                started: object = await factory.start(session)
                handle = published_handle(started, session_id, name)
                self._handles[key] = handle
                _ = self._registry.mark_available(name.value)
                return handle
            except BaseException as error:
                _ = self._handles.pop(key, None)
                await discard_factory(factory, session_id)
                publish_unavailable(self._registry, name, "start", error)
                raise

    async def stop(self, session_id: str, feature: FeatureName | str) -> None:
        """Release one feature. A repeated stop is a no-op."""
        safe = confirmed_session_id(session_id)
        name = confirmed_feature(feature)
        key = (safe, name)
        async with self._gates[key]:
            if key not in self._handles:
                return
            factory = self._factories.get(name)
            if factory is None:
                raise unsupported_feature(name)
            try:
                await factory.stop(safe)
            except BaseException as error:
                publish_unavailable(self._registry, name, "stop", error)
                raise
            _ = self._handles.pop(key, None)
            _ = self._registry.mark_stopped(name.value)

    async def stop_session(self, session_id: str) -> None:
        """Stop every live feature of one session, continuing after failures."""
        safe = confirmed_session_id(session_id)
        errors: list[BaseException] = []
        for name in self.active_features(safe):
            try:
                await self.stop(safe, name)
            except BaseException as error:
                errors.append(error)
        if errors:
            raise errors[0]

    async def close_before(self, deadline: float) -> None:
        """Release every live E2 handle before the shutdown deadline."""
        del deadline
        errors: list[BaseException] = []
        for session_id in sorted({owner for owner, _ in self._handles}):
            try:
                await self.stop_session(session_id)
            except BaseException as error:
                errors.append(error)
        if errors:
            raise errors[0]

    def get(self, session_id: str, feature: FeatureName | str) -> FeatureHandle | None:
        """Return a published handle without starting or stopping anything."""
        return self._handles.get((confirmed_session_id(session_id), confirmed_feature(feature)))

    def is_active(self, session_id: str, feature: FeatureName | str) -> bool:
        """Report whether this lifecycle published the session feature."""
        return (confirmed_session_id(session_id), confirmed_feature(feature)) in self._handles

    def active_features(self, session_id: str) -> tuple[FeatureName, ...]:
        """The live capabilities of one session in stable order."""
        safe = confirmed_session_id(session_id)
        found = [name for (owner, name) in self._handles if owner == safe]
        return tuple(sorted(found, key=feature_order))


__all__ = [
    "FeatureFactory",
    "FeatureHandle",
    "FeatureLifecycle",
    "FeatureName",
    "FeatureRegistry",
    "FeatureStatus",
]
