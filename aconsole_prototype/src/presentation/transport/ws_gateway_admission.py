"""Admit a WebSocket connection before any subscription or task exists."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable
from dataclasses import dataclass

from application.use_cases.read_app_snapshot import Principal
from core.errors.aconsole_error import AconsoleError
from presentation.transport.loopback_guard import LoopbackGuard
from presentation.transport.ws_gateway_protocol import WebSocketPort


@dataclass(frozen=True, slots=True)
class _Payload:
    project_id: str


@dataclass(frozen=True, slots=True)
class _Command:
    payload: _Payload


@dataclass(frozen=True, slots=True)
class _Transport:
    origin: str
    token: str


@dataclass(frozen=True, slots=True)
class _SessionPowers:
    project_id: str
    token: str


def admit(
    socket: WebSocketPort,
    principal: Principal,
    allowed_origins: frozenset[str],
    guard: LoopbackGuard | None,
) -> bool:
    """Return whether Origin, powers, and principal allow the connection."""
    if principal.project_id == "":
        return False
    origin = socket_origin(socket)
    if origin is not None and origin not in allowed_origins:
        return False
    token = socket_token(socket)
    if guard is None or origin is None or not token:
        return True
    try:
        _ = guard.invoke(
            _Transport(origin, token),
            _SessionPowers(principal.project_id, token),
            _Command(_Payload(principal.project_id)),
            lambda _confirmed: None,
        )
    except AconsoleError:
        return False
    return True


def socket_origin(socket: WebSocketPort) -> str | None:
    origin = getattr(socket, "origin", None)
    return origin if isinstance(origin, str) and origin else None


def socket_token(socket: WebSocketPort) -> str:
    token = getattr(socket, "token", None)
    return token if isinstance(token, str) else ""


async def close_socket(socket: WebSocketPort) -> None:
    close = getattr(socket, "close", None)
    if callable(close):
        value = close()
        if inspect.isawaitable(value):
            _ = await _await(value)


async def _await(value: Awaitable[object]) -> object:
    return await value
