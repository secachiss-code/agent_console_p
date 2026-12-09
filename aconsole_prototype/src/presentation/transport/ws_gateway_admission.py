"""Admit a WebSocket connection before any subscription or task exists."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable

from application.use_cases.read_app_snapshot import Principal
from presentation.transport.ws_gateway_protocol import WebSocketPort

type ClientAuthenticator = Callable[[str, str, str], bool]


def admit(
    socket: WebSocketPort,
    principal: Principal,
    allowed_origins: frozenset[str],
    authenticate: ClientAuthenticator | None,
) -> bool:
    """Check the project and authenticate a socket configured for browser access."""
    if not principal.project_id:
        return False
    origin = socket_origin(socket)
    if authenticate is not None:
        token = socket_token(socket)
        return bool(origin and token and authenticate(origin, token, principal.project_id))
    return origin is None or origin in allowed_origins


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
