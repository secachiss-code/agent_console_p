"""Start helpers for the E0 composition root.

They keep the target file to the ownership order: settings, bind, ready.
"""

from __future__ import annotations

import asyncio
import inspect
import sqlite3
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import TypeGuard

import sqlcipher3

from bootstrap.app_config import AppConfig
from bootstrap.bounded_stages import Stage, run_stages
from bootstrap.e0_runtime import E0Runtime
from bootstrap.free_threading import start_note
from bootstrap.gateway_port_protocol import GatewayPort, LoopbackEndpoint
from bootstrap.loopback_gateway import LoopbackGateway
from bootstrap.rollback_timeout import RollbackTimeout
from bootstrap.settings_lease import SettingsLease
from bootstrap.shutdown_protocol import DaemonHost, ShutdownOwner
from presentation.transport.ws_gateway import WsGateway


def coerce_config(source: object) -> AppConfig:
    if isinstance(source, AppConfig):
        return source
    if isinstance(source, (str, Path)):
        return AppConfig(settings_path=Path(source))
    return AppConfig()


def open_settings(source: object, config: AppConfig) -> SettingsLease:
    if isinstance(source, AppConfig):
        if source.settings_path is None:
            raise ValueError("AppConfig.settings_path is required for E0")
        return SettingsLease.open(source.settings_path, source.read_password)
    if isinstance(source, (str, Path)):
        return SettingsLease.open(Path(source), config.read_password)
    if isinstance(source, (sqlite3.Connection, sqlcipher3.Connection)):
        return SettingsLease.adopt_connection(source)
    return SettingsLease.adopt_manager(source)


def coerce_gateway(gateway: object, config: AppConfig) -> GatewayPort:
    if gateway is None:
        return _browser_only_gateway(config)
    if isinstance(gateway, WsGateway):
        return LoopbackGateway(gateway)
    if not _is_gateway_port(gateway):
        raise TypeError("E0 gateway must expose start() and aclose()")
    return gateway


def _browser_only_gateway(config: AppConfig) -> GatewayPort:
    from bootstrap.browser_access import BrowserAccess
    from bootstrap.browser_gateway import browser_gateway, catchup
    from contracts.command_dto import AppSnapshotParams, CatchupParams
    from contracts.snapshot_dto import AppSnapshot, SnapshotEnvelope
    from presentation.transport.event_ring import EventRing
    from presentation.transport.rpc_router import RpcRouter

    ring = EventRing(1024, 2**20)
    router = RpcRouter()
    router.register(
        "app.snapshot",
        AppSnapshotParams,
        lambda _principal, _params: SnapshotEnvelope(
            epoch=config.epoch, snapshot=AppSnapshot(seq=0, sessions=(), nodes=()),
        ),
    )
    router.register("events.catchup", CatchupParams, lambda _p, p: catchup(ring, config.epoch, p))
    gateway, _socket = browser_gateway(config, router, BrowserAccess("local"))
    return gateway


async def start_gateway(gateway: GatewayPort, config: AppConfig) -> LoopbackEndpoint:
    result = await _await_value(_call_start(gateway.start, config))
    return _endpoint_from(result, gateway, config)


def attach_state(gateway: object, runtime: E0Runtime) -> None:
    attach = getattr(gateway, "set_state", None)
    if callable(attach):
        _ = attach(runtime.health, runtime.snapshot)


async def close_gateway_quietly(gateway: object) -> None:
    close = getattr(gateway, "aclose", None)
    if not callable(close):
        return
    try:
        _ = await _await_value(close())
    except Exception:
        return


def close_settings_quietly(settings: SettingsLease) -> None:
    try:
        settings.close()
    except Exception:
        return


def _is_gateway_port(value: object) -> TypeGuard[GatewayPort]:
    return callable(getattr(value, "start", None)) and callable(
        getattr(value, "aclose", None),
    )


def _call_start(start: Callable[..., object], config: AppConfig) -> object:
    try:
        signature = inspect.signature(start)
    except TypeError, ValueError:
        return start(config)
    positional = tuple(
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    if len(positional) == 0:
        return start()
    if len(positional) == 1:
        return start(config)
    return start(config.host, config.port)


async def _await_value(value: object) -> object:
    if _is_awaitable(value):
        return await value
    return value


def _is_awaitable(value: object) -> TypeGuard[Awaitable[object]]:
    return inspect.isawaitable(value)


def _endpoint_from(result: object, gateway: object, config: AppConfig) -> LoopbackEndpoint:
    if isinstance(result, LoopbackEndpoint):
        return result
    if _is_address(result):
        return LoopbackEndpoint(result[0], result[1])
    nested: object = getattr(gateway, "endpoint", None)
    if isinstance(nested, LoopbackEndpoint):
        return nested
    return LoopbackEndpoint(config.host, config.port)


def _is_address(value: object) -> TypeGuard[tuple[str, int]]:
    return (
        isinstance(value, tuple)
        and len(value) >= 2  # pyright: ignore[reportUnknownArgumentType]
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


async def roll_back_start(home: ShutdownOwner | None, transport: GatewayPort | None,
                          settings: SettingsLease, error: BaseException, window: float) -> None:
    """Release exactly what a failed start created, each once and within ``window``.

    An open project holds a thread that would keep the process alive, so an
    overrun is raised as ``RollbackTimeout`` for the process entry to exit 124.
    """
    loop = asyncio.get_running_loop()
    stages: list[Stage] = []
    if home is not None:
        stages.append(("home.close_before", partial(home.close_before, loop.time() + window)))
    stages.append(("gateway.aclose", partial(close_gateway_quietly, transport)))
    report = await run_stages(stages, loop.time() + window)
    close_settings_quietly(settings)
    if report.timed_out:
        late = ", ".join(report.unfinished) or "a stage"
        raise RollbackTimeout(f"startup rollback overran its window: {late}") from error


def report_started(container: DaemonHost) -> None:
    runtime: object = getattr(container, "runtime", None)
    if isinstance(runtime, E0Runtime):
        print(f"aconsoled listening at {runtime.base_url} ({start_note()})", flush=True)
    else:
        print(f"aconsoled e0 modules={len(container.loaded_modules)}", flush=True)


__all__ = [
    "attach_state",
    "close_gateway_quietly",
    "close_settings_quietly",
    "coerce_config",
    "coerce_gateway",
    "open_settings",
    "roll_back_start",
    "start_gateway",
]
