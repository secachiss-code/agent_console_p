"""Bind the E0 loopback listener and route health, snapshot, and WebSocket.

The listener owns one real ``asyncio`` server on a loopback host. HTTP GET
``/health`` and ``/snapshot`` answer without a selected project. ``/ws``
performs the RFC 6455 handshake and passes the resulting adapter to W01's
``WsGateway.serve``. Closing the gateway stops new accepts and closes every
connection it still owns.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from bootstrap import loopback_limits as limits
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.gateway_port_protocol import LoopbackEndpoint
from bootstrap.loopback_hooks import HOOK_PATH, HookHandler, serve_hook
from bootstrap.loopback_http import (
    MAX_HEADERS,
    bound_address,
    read_request,
    respond,
    respond_json,
    static_document,
)
from bootstrap.loopback_ws_handshake import accept_websocket
from presentation.transport.ws_gateway import WsGateway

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
        browser_access: BrowserAccess | None = None,
    ) -> None:
        self._browser_access: BrowserAccess | None = browser_access
        self._websocket: WsGateway | None = websocket
        self._health: HealthSource = health if health is not None else _default_health
        self._snapshot: SnapshotSource = snapshot if snapshot is not None else _default_snapshot
        self._client_dir: Path | None = client_dir
        self._static_root: Path | None = None
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._endpoint: LoopbackEndpoint | None = None
        self.hook: HookHandler | None = None
        # Set by the owner when the daemon stops: a hook that is already connected
        # gets 503 instead of a decision that nobody would carry out.
        self.stopping: bool = False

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
        if self._browser_access is not None:
            self._browser_access.bind(self._endpoint.port)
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
        _ = await asyncio.gather(*map(limits.finish, writers))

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
        if len(self._writers) >= limits.CONNECTIONS:
            writer.transport.abort()
            return
        self._writers.add(writer)
        try:
            request = await read_request(reader)
            if request is None:
                return
            method, target, headers = request
            parsed = urlsplit(target)
            if self._browser_access is not None and not self._browser_access.host_allowed(headers):
                await respond(writer, HTTPStatus.MISDIRECTED_REQUEST, b"")
            elif method == "POST" and parsed.path == HOOK_PATH:
                if self.stopping:
                    await respond(writer, HTTPStatus.SERVICE_UNAVAILABLE, b"")
                else:
                    await serve_hook(self.hook, reader, writer, headers)
            elif method != "GET":
                await respond(writer, HTTPStatus.METHOD_NOT_ALLOWED, b"")
            elif parsed.path == "/health":
                await respond_json(writer, self._health())
            elif parsed.path == "/bootstrap" and self._browser_access is not None:
                document = self._browser_access.bootstrap(headers)
                if document is None:
                    await respond(writer, HTTPStatus.FORBIDDEN, b"")
                else:
                    await respond_json(
                        writer, document, cookie=self._browser_access.cookie_header(),
                    )
            elif parsed.path == "/snapshot":
                await respond_json(writer, self._snapshot())
            elif parsed.path == "/ws":
                await accept_websocket(
                    self._websocket, self._browser_access, reader, writer, headers, parsed.query,
                )
            elif self._static_root is not None:
                document = static_document(self._static_root, parsed.path)
                if document is None:
                    await respond(writer, HTTPStatus.NOT_FOUND, b"")
                else:
                    body, content_type = document
                    await respond(writer, HTTPStatus.OK, body, content_type=content_type)
            else:
                await respond(writer, HTTPStatus.NOT_FOUND, b"")
        except ConnectionError, OSError, asyncio.IncompleteReadError:
            return
        except Exception:
            await respond(writer, HTTPStatus.INTERNAL_SERVER_ERROR, b"")
        finally:
            await limits.finish(writer)
            self._writers.discard(writer)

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
