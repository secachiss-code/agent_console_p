"""Values exchanged by the optional Ingest lifecycle and its consumers.

The listener is separate from E0, so a failed bind or early consumer exit
leaves the daemon, WS transport, and project access untouched.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field

from bootstrap.ingest_enums import FeatureState
from bootstrap.loopback_http import bound_address
from contracts.snapshot_dto import FeatureSnapshot

_LOOPBACK_HOSTS = frozenset(("127.0.0.1", "::1", "localhost"))


def _empty_details() -> dict[str, object]:
    return {}


@dataclass(frozen=True, slots=True)
class SafeError:
    """A diagnostic safe to publish in a snapshot or expose to the UI."""

    code: str
    message: str
    details: Mapping[str, object] = field(default_factory=_empty_details)

    @property
    def reason(self) -> str:
        return self.code

    def as_snapshot(self) -> dict[str, object]:
        return {
            "reason": self.code,
            "message": self.message,
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class FeatureStatus:
    """The current state and, after a refusal, its safe reason."""

    name: str
    state: FeatureState = FeatureState.STOPPED
    reason: str | None = None
    message: str | None = None
    details: Mapping[str, object] = field(default_factory=_empty_details)

    @property
    def available(self) -> bool:
        return self.state is FeatureState.READY

    @property
    def unavailable(self) -> bool:
        return not self.available

    @property
    def status(self) -> str:
        return self.state.value

    @property
    def unavailable_reason(self) -> str | None:
        return self.reason

    @property
    def error(self) -> SafeError | None:
        if self.reason is None:
            return None
        return SafeError(self.reason, self.message or "", self.details)

    def as_snapshot(self) -> FeatureSnapshot:
        return FeatureSnapshot(
            name=self.name,
            state=self.state.value,
            status=self.state.value,
            available=self.available,
            reason=self.reason,
            message=self.message,
        )

    def snapshot(self) -> FeatureSnapshot:
        return self.as_snapshot()


@dataclass(frozen=True, slots=True)
class IngestConfig:
    """Inputs needed to bind Ingest and wait for its readiness signal.

    A callable consumer receives IngestContext (or endpoint and event when it
    has two positional parameters) and sets the event before returning.
    Awaitables, tasks, and objects with start_until_ready are accepted as-is.
    """

    host: str = "127.0.0.1"
    port: int = 0
    deadline: float = 5.0
    readiness_timeout: float | None = None
    consumer: object | None = None
    readiness: object | None = None
    backlog: int = 100

    def __post_init__(self) -> None:
        if self.host not in _LOOPBACK_HOSTS:
            raise ValueError("Ingest listener must bind a loopback host")
        if not 0 <= self.port <= 65535:
            raise ValueError("Ingest listener port is outside 0..65535")
        if self.deadline <= 0:
            raise ValueError("Ingest readiness deadline must be positive")
        if self.readiness_timeout is not None and self.readiness_timeout <= 0:
            raise ValueError("Ingest readiness timeout must be positive")
        if self.backlog < 1:
            raise ValueError("Ingest listener backlog must be positive")

    @property
    def timeout(self) -> float:
        """The effective readiness deadline in seconds."""
        if self.readiness_timeout is not None:
            return self.readiness_timeout
        return self.deadline


@dataclass(frozen=True, slots=True)
class IngestEndpoint:
    """The actual address an Ingest listener bound."""

    host: str
    port: int
    server: asyncio.Server | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    @classmethod
    def from_server(cls, server: asyncio.Server) -> IngestEndpoint:
        host, port = bound_address(server)
        return cls(host=host, port=port, server=server)

    @property
    def address(self) -> tuple[str, int]:
        return (self.host, self.port)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"


@dataclass(frozen=True, slots=True)
class IngestContext:
    """Passed to a consumer that must signal readiness itself."""

    endpoint: IngestEndpoint
    ready: asyncio.Event

    @property
    def host(self) -> str:
        return self.endpoint.host

    @property
    def port(self) -> int:
        return self.endpoint.port

    @property
    def address(self) -> tuple[str, int]:
        return self.endpoint.address

    @property
    def server(self) -> asyncio.Server | None:
        return self.endpoint.server

    def mark_ready(self) -> None:
        self.ready.set()


class IngestStoppedBeforeReady(RuntimeError):
    """The consumer task finished before it confirmed readiness."""

    def __init__(self, message: str = "Ingest consumer stopped before readiness") -> None:
        super().__init__(message)


class IngestReadinessTimeout(TimeoutError):
    """The consumer did not confirm readiness under the deadline."""


__all__ = [
    "FeatureStatus",
    "IngestConfig",
    "IngestContext",
    "IngestEndpoint",
    "IngestReadinessTimeout",
    "IngestStoppedBeforeReady",
    "SafeError",
]
