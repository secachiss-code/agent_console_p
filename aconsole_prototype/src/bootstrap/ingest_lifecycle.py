"""Start or refuse Ingest without stopping the daemon.

E0 owns settings, the WS listener, and project access. Ingest is optional: its
listener binds only after E0 is already ready. A busy port, an early consumer
exit, or a missed readiness deadline closes the partial Ingest resources, stores
a safe unavailable reason in the feature registry, and returns that status. The
next successful start replaces the reason. A hook-required profile consults the
same status before it is allowed to allocate a PTY.
"""

from __future__ import annotations

import asyncio
from typing import final

from bootstrap.feature_registry import FeatureRegistry, features
from bootstrap.ingest_consumer_support import (
    close_server,
    start_consumer,
    stop_consumer,
    wait_for_readiness,
)
from bootstrap.ingest_dto import (
    FeatureStatus,
    IngestConfig,
    IngestContext,
    IngestEndpoint,
    IngestReadinessTimeout,
    IngestStoppedBeforeReady,
    SafeError,
)
from bootstrap.ingest_enums import INGEST_FEATURE, FeatureState, HookPolicy
from bootstrap.ingest_error_support import safe_error
from bootstrap.ingest_gates import IngestGates
from bootstrap.ingest_profile_dto import ProfilePolicy
from bootstrap.ingest_profile_support import (
    ensure_profile_can_launch,
    profile_can_launch,
    profile_requires_hooks,
)


@final
class IngestLifecycle:
    """Own the optional Ingest listener and its published feature status."""

    def __init__(self, registry: FeatureRegistry | None = None) -> None:
        self._features: FeatureRegistry = features if registry is None else registry
        self._server: asyncio.AbstractServer | None = None
        self._consumer_task: asyncio.Task[None] | None = None
        self._consumer: object | None = None
        self._endpoint: IngestEndpoint | None = None
        self._gates: IngestGates = IngestGates()

    @property
    def features(self) -> FeatureRegistry:
        return self._features

    @property
    def endpoint(self) -> IngestEndpoint | None:
        return self._endpoint

    @property
    def status(self) -> FeatureStatus:
        return self._features.status(INGEST_FEATURE)

    async def start(self, config: IngestConfig) -> FeatureStatus:
        """Bind, wait for readiness, and publish ready or a safe unavailable."""
        async with self._gates[INGEST_FEATURE]:
            current = self.status
            if self._server is not None and current.available:
                return current
            await self._release()
            _ = self._features.mark_starting(INGEST_FEATURE)
            server: asyncio.Server | None = None
            task: asyncio.Task[None] | None = None
            consumer = config.consumer
            try:
                server = await asyncio.start_server(
                    _discard_ingest_client,
                    config.host,
                    config.port,
                    backlog=config.backlog,
                )
                endpoint = IngestEndpoint.from_server(server)
                ready = asyncio.Event()
                context = IngestContext(endpoint, ready)
                readiness = ready if config.readiness is None else config.readiness
                if consumer is not None:
                    task = start_consumer(consumer, context)
                elif config.readiness is None:
                    ready.set()
                await wait_for_readiness(readiness, task, config.timeout)
            except asyncio.CancelledError:
                await close_server(server)
                await stop_consumer(task, consumer)
                _ = self._features.mark_unavailable(
                    INGEST_FEATURE,
                    safe_error("Ingest start was cancelled"),
                )
                raise
            except Exception as error:
                await close_server(server)
                await stop_consumer(task, consumer)
                return self._features.mark_unavailable(
                    INGEST_FEATURE,
                    safe_error(error),
                )
            self._server = server
            self._consumer_task = task
            self._consumer = consumer
            self._endpoint = endpoint
            return self._features.mark_available(INGEST_FEATURE)

    async def start_until_ready(self, config: IngestConfig) -> FeatureStatus:
        """Compatibility name for the reference lifecycle entry."""
        return await self.start(config)

    async def stop(self) -> None:
        """Release the listener and always extract the consumer task result."""
        async with self._gates[INGEST_FEATURE]:
            await self._release()
            _ = self._features.mark_stopped(INGEST_FEATURE)

    async def close_before(self, deadline: float) -> None:
        """Stop Ingest before the daemon-wide shutdown deadline."""
        del deadline
        await self.stop()

    async def _release(self) -> None:
        server = self._server
        task = self._consumer_task
        consumer = self._consumer
        self._server = None
        self._consumer_task = None
        self._consumer = None
        self._endpoint = None
        await close_server(server)
        await stop_consumer(task, consumer)


async def _discard_ingest_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    del reader
    writer.close()
    try:
        await writer.wait_closed()
    except ConnectionError, OSError:
        return


_lifecycle = IngestLifecycle(features)
ensure_profile_allowed = ensure_profile_can_launch


async def start_ingest(config: IngestConfig) -> FeatureStatus:
    """Start Ingest for the process without changing E0 readiness."""
    return await _lifecycle.start(config)


async def stop_ingest() -> None:
    """Stop Ingest. A repeat is a no-op and still publishes ``stopped``."""
    await _lifecycle.stop()


def current_ingest_status() -> FeatureStatus:
    return _lifecycle.status


def ingest_endpoint() -> IngestEndpoint | None:
    return _lifecycle.endpoint


__all__ = [
    "FeatureRegistry",
    "FeatureState",
    "FeatureStatus",
    "HookPolicy",
    "INGEST_FEATURE",
    "IngestConfig",
    "IngestContext",
    "IngestEndpoint",
    "IngestLifecycle",
    "IngestReadinessTimeout",
    "IngestStoppedBeforeReady",
    "ProfilePolicy",
    "SafeError",
    "current_ingest_status",
    "ensure_profile_allowed",
    "ensure_profile_can_launch",
    "features",
    "ingest_endpoint",
    "profile_can_launch",
    "profile_requires_hooks",
    "safe_error",
    "start_ingest",
    "stop_ingest",
]
