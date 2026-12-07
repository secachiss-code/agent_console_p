"""Bind the E0 loopback listener and route health, snapshot, and WebSocket.

The listener owns one real ``asyncio`` server on a loopback host. HTTP GET
``/health`` and ``/snapshot`` answer without a selected project. ``/ws``
performs the RFC 6455 handshake and passes the resulting adapter to W01's
``WsGateway.serve``. Closing the gateway stops new accepts and closes every
connection it still owns.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import Callable, Mapping
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.gateway_port_protocol import LoopbackEndpoint
from bootstrap.loopback_http import (
    MAX_HEADERS,
    bound_address,
    first,
    read_request,
    respond,
    respond_json,
    static_document,
)
from bootstrap.loopback_websocket import LoopbackWebSocket
from presentation.transport.ws_gateway import WsGateway

_WEBSOCKET = "websocket"
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

type HealthSource = Callable[[], Mapping[str, object]]
type SnapshotSource = Callable[[], object]


class LoopbackGateway:
    """One bound HTTP/WebSocket listener around the W01 gateway."""

    def __init__(
        self,
        websocket: WsGateway | None = None,
        *,
        health: HealthSource | None = None,
        snapshot: SnapshotSource | None = None,
        client_dir: Path | None = None,
    ) -> None:
        self._websocket: WsGateway | None = websocket
        self._health: HealthSource = health if health is not None else _default_health
        self._snapshot: SnapshotSource = snapshot if snapshot is not None else _default_snapshot
        self._client_dir: Path | None = client_dir
        self._static_root: Path | None = None
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._endpoint: LoopbackEndpoint | None = None

    @property
    def endpoint(self) -> LoopbackEndpoint | None:
        return self._endpoint

    async def start(self, config: AppConfig) -> LoopbackEndpoint:
        """Bind ``config.host``/``config.port`` and return the actual address."""
        if self._server is not None:
            if self._endpoint is None:
                raise RuntimeError("E0 listener has no endpoint")
            return self._endpoint
        client_dir = config.client_dir if config.client_dir is not None else self._client_dir
        self._static_root = _static_root(client_dir)
        server = await asyncio.start_server(
            self._handle_client,
            config.host,
            config.port,
            limit=MAX_HEADERS,
        )
        self._server = server
        self._endpoint = LoopbackEndpoint(*bound_address(server))
        return self._endpoint

    def set_state(self, health: HealthSource, snapshot: SnapshotSource) -> None:
        """Attach the runtime views once the E0 value exists."""
        self._health = health
        self._snapshot = snapshot

    async def stop_accepting(self) -> None:
        """Drop the listener while keeping already accepted streams open.

        ``Server.close`` is synchronous and releases the listening socket at
        once. ``wait_closed`` would also wait for every accepted stream, which
        belongs to the later E0 close stage and must not delay E3 → E1.
        """
        self._close_listener()

    async def aclose(self) -> None:
        """Stop accepting, then close every accepted stream."""
        self._close_listener()
        writers = tuple(self._writers)
        self._writers.clear()
        for writer in writers:
            writer.close()
        for writer in writers:
            try:
                await writer.wait_closed()
            except ConnectionError, OSError:
                continue

    def _close_listener(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._writers.add(writer)
        try:
            request = await read_request(reader)
            if request is None:
                return
            method, target, headers = request
            parsed = urlsplit(target)
            if method != "GET":
                await respond(writer, HTTPStatus.METHOD_NOT_ALLOWED, b"")
            elif parsed.path == "/health":
                await respond_json(writer, self._health())
            elif parsed.path == "/snapshot":
                await respond_json(writer, self._snapshot())
            elif parsed.path == "/ws":
                await self._serve_websocket(reader, writer, headers, parsed.query)
            elif self._static_root is not None:
                document = static_document(self._static_root, parsed.path)
                if document is None:
                    await respond(writer, HTTPStatus.NOT_FOUND, b"")
                else:
                    body, content_type = document
                    await respond(
                        writer,
                        HTTPStatus.OK,
                        body,
                        content_type=content_type,
                    )
            else:
                await respond(writer, HTTPStatus.NOT_FOUND, b"")
        except ConnectionError, OSError, asyncio.IncompleteReadError:
            return
        except Exception:
            await respond(writer, HTTPStatus.INTERNAL_SERVER_ERROR, b"")
        finally:
            self._writers.discard(writer)
            if not writer.is_closing():
                writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError, OSError:
                pass

    async def _serve_websocket(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: Mapping[str, str],
        query: str,
    ) -> None:
        if self._websocket is None:
            await respond(writer, HTTPStatus.NOT_IMPLEMENTED, b"")
            return
        if headers.get("upgrade", "").lower() != _WEBSOCKET:
            await respond(writer, HTTPStatus.BAD_REQUEST, b"")
            return
        key = headers.get("sec-websocket-key", "")
        if key == "":
            await respond(writer, HTTPStatus.BAD_REQUEST, b"")
            return
        accept = base64.b64encode(
            hashlib.sha1(f"{key}{_GUID}".encode()).digest(),
        ).decode("ascii")
        writer.write(
            (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii"),
        )
        await writer.drain()
        values = parse_qs(query)
        socket = LoopbackWebSocket(
            reader,
            writer,
            origin=headers.get("origin", ""),
            token=headers.get("x-aconsole-token") or first(values, "token"),
        )
        principal = Principal(project_id=first(values, "project_id"))
        await self._websocket.serve(socket, principal)


def _static_root(client_dir: Path | None) -> Path | None:
    if client_dir is None:
        return None
    root = client_dir.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"E0 client directory is missing: {root}")
    if not (root / "index.html").is_file():
        raise ValueError(f"E0 client directory has no index.html: {root}")
    return root


def _default_health() -> Mapping[str, object]:
    return {
        "status": "ok",
        "ready": True,
        "echelons": {"e0": True, "e1": False, "e2": False, "e3": False},
    }


def _default_snapshot() -> object:
    return {
        "epoch": "e0",
        "snapshot": {"seq": 0, "sessions": [], "nodes": []},
    }


__all__ = ["LoopbackGateway"]
