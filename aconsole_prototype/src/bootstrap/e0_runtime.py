"""Owned E0 state returned by the composition root.

E0 owns settings, the loopback listener, and the project-free health and
snapshot views. E1, E2, and E3 are not part of this value and their factory
counters stay at zero until their own activation cards run.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TypeGuard

from bootstrap.app_config import AppConfig
from bootstrap.echelon import Echelon
from bootstrap.free_threading import runtime_status
from bootstrap.gateway_port_protocol import GatewayPort, LoopbackEndpoint
from bootstrap.settings_lease import SettingsConnection, SettingsLease
from contracts.snapshot_dto import AppSnapshot, FeatureSnapshot, SnapshotEnvelope

type FeatureSource = Callable[[], Mapping[str, FeatureSnapshot]]


@dataclass(slots=True)
class E0Runtime:
    """The start gate. ``ready`` becomes true only after settings and bind."""

    loaded_modules: tuple[str, ...]
    endpoint: LoopbackEndpoint
    settings: SettingsLease
    gateway: GatewayPort
    config: AppConfig
    feature_source: FeatureSource | None = None
    project_open: Callable[[], bool] | None = None
    opened_echelons: tuple[Echelon, ...] = (Echelon.E0,)
    factory_counts: dict[str, int] = field(
        default_factory=lambda: {"e1": 0, "e2": 0, "e3": 0},
    )
    _accepting: bool = field(default=True, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    @property
    def ready(self) -> bool:
        return self._accepting and not self._closed and not self.settings.closed

    @property
    def accepting(self) -> bool:
        return self._accepting and not self._closed

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def connection(self) -> SettingsConnection:
        return self.settings.connection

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
    def base_url(self) -> str:
        return self.endpoint.base_url

    @property
    def websocket_url(self) -> str:
        return self.endpoint.websocket_url

    @property
    def settings_connection(self) -> SettingsConnection:
        return self.settings.connection

    def health(self) -> dict[str, object]:
        """Report readiness and the currently published project contour."""
        ready = self.ready
        project_open = self.project_open is not None and self.project_open()
        return {
            "status": "ok" if ready else "closed",
            "ready": ready,
            "epoch": self.config.epoch,
            "endpoint": {
                "host": self.endpoint.host,
                "port": self.endpoint.port,
                "base_url": self.endpoint.base_url,
            },
            "settings": {
                "open": not self.settings.closed,
                "path": None if self.settings.path is None else str(self.settings.path),
            },
            "echelons": {
                "e0": ready,
                "e1": project_open,
                "e2": False,
                "e3": False,
            },
            "factories": {**self.factory_counts, "e1": int(project_open)},
            "features": self.feature_statuses(),
            "runtime": runtime_status(),
        }

    def feature_statuses(self) -> dict[str, FeatureSnapshot]:
        """Return optional feature diagnostics from the live registry."""
        if self.feature_source is not None:
            return dict(self.feature_source())
        from bootstrap.feature_registry import features

        return features.snapshot()

    def snapshot(self) -> SnapshotEnvelope:
        """Return the empty project-free snapshot. No project is selected."""
        return SnapshotEnvelope(
            epoch=self.config.epoch,
            snapshot=AppSnapshot(seq=0, sessions=(), nodes=()),
            features=self.feature_statuses(),
        )

    async def stop_accepting(self) -> None:
        """Drop readiness and stop the listener without closing live clients."""
        if not self._accepting:
            return
        self._accepting = False
        closer = getattr(self.gateway, "stop_accepting", None)
        if not callable(closer):
            return
        result: object = closer()
        if _is_awaitable(result):
            _ = await result

    async def close_before(self, deadline: float) -> None:
        """Release E0 before ``deadline``; the listener is already closed."""
        del deadline
        try:
            await self.stop_accepting()
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        """Stop accepting connections, then release the settings contour."""
        if self._closed:
            return
        self._closed = True
        try:
            try:
                await self.stop_accepting()
            finally:
                await self.gateway.aclose()
        finally:
            self.settings.close()


def _is_awaitable(value: object) -> TypeGuard[Awaitable[object]]:
    return inspect.isawaitable(value)


__all__ = ["E0Runtime"]
