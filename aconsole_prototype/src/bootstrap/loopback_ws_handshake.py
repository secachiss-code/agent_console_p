"""Validate and upgrade the daemon's WebSocket handshake."""

from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import Mapping
from http import HTTPStatus
from urllib.parse import parse_qs

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_access import BrowserAccess
from bootstrap.loopback_http import first, respond
from bootstrap.loopback_limits import drain
from bootstrap.loopback_websocket import LoopbackWebSocket
from presentation.transport.ws_gateway import WsGateway

_WEBSOCKET = "websocket"
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


async def accept_websocket(
    websocket: WsGateway | None,
    access: BrowserAccess | None,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    headers: Mapping[str, str],
    query: str,
) -> None:
    if websocket is None:
        await respond(writer, HTTPStatus.NOT_IMPLEMENTED, b"")
        return
    if headers.get("upgrade", "").lower() != _WEBSOCKET:
        await respond(writer, HTTPStatus.BAD_REQUEST, b"")
        return
    key = headers.get("sec-websocket-key", "")
    if key == "":
        await respond(writer, HTTPStatus.BAD_REQUEST, b"")
        return
    values = parse_qs(query)
    origin = headers.get("origin", "")
    project_id = first(values, "project_id")
    token = (
        headers.get("x-aconsole-token") or first(values, "token")
        if access is None else access.token(headers)
    )
    epoch = "" if access is None else access.epoch_of(project_id)
    if access is not None and not (
        access.authorize(origin, token, project_id)
        and first(values, "epoch") in ("", epoch)
    ):
        await respond(writer, HTTPStatus.FORBIDDEN, b"")
        return
    accept = base64.b64encode(
        hashlib.sha1(f"{key}{_GUID}".encode(), usedforsecurity=False).digest(),
    ).decode("ascii")
    writer.write(
        (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii"),
    )
    await drain(writer)
    socket = LoopbackWebSocket(reader, writer, origin=origin, token=token)
    principal = Principal(project_id=project_id, actor_id="local-browser", epoch=epoch or "")
    await websocket.serve(socket, principal)
