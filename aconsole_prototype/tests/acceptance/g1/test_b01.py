"""B01: E0 starts through the composition root without selecting a project.

The success path binds a real loopback socket, serves health and the empty
snapshot, and reports zero E1/E2/E3 factories. The boundary path makes the
gateway bind fail and proves the already opened settings connection is closed.
"""

from __future__ import annotations

import asyncio
import http.client
from contextlib import AbstractContextManager
from pathlib import Path
from typing import override

import msgspec
import pytest

from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer
from bootstrap.echelon import Echelon
from bootstrap.gateway_port_protocol import LoopbackEndpoint
from bootstrap.settings_lease import SettingsConnection, SettingsLease
from contracts.snapshot_dto import SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.persistence.migrations.settings import migrated_settings
from presentation.transport.ws_gateway import WsGateway


class _HealthDoc(msgspec.Struct):
    status: str
    ready: bool
    epoch: str
    echelons: dict[str, bool]
    factories: dict[str, int]


class _SnapshotBody(msgspec.Struct):
    seq: int
    sessions: list[object]
    nodes: list[object]


class _SnapshotDoc(msgspec.Struct):
    epoch: str
    snapshot: _SnapshotBody


class _SettingsSpy(AbstractContextManager[SettingsConnection]):
    """Record that E0 exited the settings context on a failed bind."""

    def __init__(self, path: Path) -> None:
        self._manager: AbstractContextManager[SettingsConnection] = migrated_settings(
            path,
            read_password=_password,
        )
        self.closed: bool = False

    @override
    def __enter__(self) -> SettingsConnection:  # pyright: ignore[reportMissingSuperCall]
        return self._manager.__enter__()

    @override
    def __exit__(self, *_: object) -> bool:
        self.closed = True
        return bool(self._manager.__exit__(None, None, None))


class _FailingGateway:
    def __init__(self) -> None:
        self.closed: bool = False

    async def start(self, config: AppConfig) -> LoopbackEndpoint:
        _ = config
        raise RuntimeError("loopback bind refused")

    async def aclose(self) -> None:
        self.closed = True


def test_e0_starts_without_a_project_and_serves_health_and_snapshot(tmp_path: Path) -> None:
    asyncio.run(_e0_without_project(tmp_path))


def test_gateway_bind_failure_closes_the_open_settings_connection(tmp_path: Path) -> None:
    asyncio.run(_failed_bind_closes_settings(tmp_path))


async def _e0_without_project(tmp_path: Path) -> None:
    container = AppContainer.boot()
    runtime = await container.start_e0(
        AppConfig(settings_path=tmp_path / "settings.db", read_password=_password),
        WsGateway(),
    )
    try:
        assert runtime.ready
        assert runtime.opened_echelons == (Echelon.E0,)
        assert runtime.factory_counts == {"e1": 0, "e2": 0, "e3": 0}
        assert runtime.loaded_modules

        host, port = runtime.endpoint.host, runtime.endpoint.port
        assert host == "127.0.0.1"
        assert port > 0
        assert await _can_connect(host, port)

        health = await _http_health(host, port)
        assert health.status == "ok"
        assert health.ready is True
        assert health.echelons == {
            "e0": True,
            "e1": False,
            "e2": False,
            "e3": False,
        }
        assert health.factories == {"e1": 0, "e2": 0, "e3": 0}

        snapshot = await _http_snapshot(host, port)
        assert snapshot.epoch == "e0"
        assert snapshot.snapshot.seq == 0
        assert snapshot.snapshot.sessions == []
        assert snapshot.snapshot.nodes == []

        local = runtime.health()
        assert local["ready"] is True
        assert local["echelons"] == {"e0": True, "e1": False, "e2": False, "e3": False}
        envelope = runtime.snapshot()
        assert isinstance(envelope, SnapshotEnvelope)
        assert envelope.snapshot.seq == 0
        assert envelope.snapshot.sessions == ()
        assert envelope.snapshot.nodes == ()

        code = await asyncio.to_thread(_touch_from_foreign_thread, runtime.settings)
        assert code == ErrorCode.POLICY_UNSUPPORTED
    finally:
        await container.aclose()

    assert runtime.closed
    assert runtime.settings.closed
    assert not await _can_connect(host, port)


async def _failed_bind_closes_settings(tmp_path: Path) -> None:
    settings = _SettingsSpy(tmp_path / "settings.db")
    gateway = _FailingGateway()
    container = AppContainer.boot()

    with pytest.raises(RuntimeError, match="loopback bind refused"):
        _ = await container.start_e0(settings, gateway)

    assert settings.closed
    assert gateway.closed
    assert container.runtime is None


def _touch_from_foreign_thread(settings: SettingsLease) -> ErrorCode:
    try:
        _ = settings.connection
    except AconsoleError as error:
        return error.code
    raise AssertionError("settings were readable outside the owning thread")


async def _can_connect(host: str, port: int) -> bool:
    try:
        _reader, writer = await asyncio.open_connection(host, port)
    except OSError:
        return False
    writer.close()
    await writer.wait_closed()
    return True


async def _http_health(host: str, port: int) -> _HealthDoc:
    raw = await asyncio.to_thread(_blocking_get, host, port, "/health")
    return msgspec.json.decode(raw, type=_HealthDoc)


async def _http_snapshot(host: str, port: int) -> _SnapshotDoc:
    raw = await asyncio.to_thread(_blocking_get, host, port, "/snapshot")
    return msgspec.json.decode(raw, type=_SnapshotDoc)


def _blocking_get(host: str, port: int, path: str) -> bytes:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        assert response.status == 200
        return body
    finally:
        connection.close()


def _password(_service: str, _account: str) -> str:
    return "b01-fixture-key"
