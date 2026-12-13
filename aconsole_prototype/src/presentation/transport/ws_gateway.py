"""Multiplex one loopback WebSocket connection over two bounded queues.

Control frames (JSON-RPC replies, live events, resync notifications) and PTY
frames share one send loop but never one queue. Control overflow closes the
client; PTY overflow drops the oldest output and asks for a resync. Every
connection owns its queues and its two tasks, so a blocked send of one client
cannot delay another client's reply. The final block removes the connection,
clears its subscriptions, and cancels both tasks.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable

from application.use_cases.read_app_snapshot import Principal
from contracts.pty_frame import PtyFrame, encode_pty_frame
from contracts.snapshot_dto import EventDelta
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_frame_queue import BoundedFrameQueues
from presentation.transport.ws_gateway_admission import ClientAuthenticator, admit, close_socket
from presentation.transport.ws_gateway_connection import Connection
from presentation.transport.ws_gateway_dto import ConnectionStats, Frame, FrameKind, OutboundFrame
from presentation.transport.ws_gateway_protocol import PtyInputSink, WebSocketPort
from presentation.transport.ws_gateway_wire import encode_event, encode_hello, encode_notice

DEFAULT_CONTROL_CAPACITY = 64
DEFAULT_PTY_CAPACITY = 256
LOOPBACK_ORIGINS: frozenset[str] = frozenset(("http://127.0.0.1", "http://localhost"))


class WsGateway:
    """Serve authorised loopback WebSocket connections."""

    def __init__(
        self,
        router: RpcRouter | None = None,
        *,
        allowed_origins: Iterable[str] | None = None,
        authenticate: ClientAuthenticator | None = None,
        control_capacity: int = DEFAULT_CONTROL_CAPACITY,
        pty_capacity: int = DEFAULT_PTY_CAPACITY,
        pty_input: PtyInputSink | None = None,
        hello_epoch: str | None = None,
        current: Callable[[Principal], bool] | None = None,
    ) -> None:
        if control_capacity < 1 or pty_capacity < 1:
            raise ValueError("frame queue capacities must be positive")
        self._router: RpcRouter = RpcRouter() if router is None else router
        self._allowed_origins: frozenset[str] = (
            LOOPBACK_ORIGINS if allowed_origins is None else frozenset(allowed_origins)
        )
        self._authenticate: ClientAuthenticator | None = authenticate
        self._control_capacity: int = control_capacity
        self._pty_capacity: int = pty_capacity
        self._pty_input: PtyInputSink | None = pty_input
        self._hello_epoch: str | None = hello_epoch
        self._current: Callable[[Principal], bool] | None = current
        self._connections: dict[int, Connection] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._next_id: int = 1

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    @property
    def connections(self) -> tuple[ConnectionStats, ...]:
        return tuple(connection.stats() for connection in self._connections.values())

    @property
    def active_task_count(self) -> int:
        return sum(1 for task in self._tasks if not task.done())

    async def serve(self, socket: WebSocketPort, principal: Principal) -> None:
        """Admit ``principal`` and serve ``socket`` until either side closes."""
        if not admit(socket, principal, self._allowed_origins, self._authenticate) or (
            self._current is not None and not self._current(principal)
        ):
            await close_socket(socket)
            return

        queues = BoundedFrameQueues(self._control_capacity, self._pty_capacity)
        connection = Connection(
            socket,
            principal,
            queues,
            self._router,
            self._pty_input,
            scoped_pty=self._authenticate is not None,
        )
        connection_id = self._next_id
        self._next_id += 1
        self._connections[connection_id] = connection
        if self._hello_epoch is not None:
            _ = queues.offer_control(
                OutboundFrame.control(encode_hello(
                    principal.project_id, principal.epoch or self._hello_epoch)),
            )

        send_task = asyncio.create_task(connection.send_loop())
        receive_task = asyncio.create_task(connection.receive_loop())
        self._tasks.update((send_task, receive_task))
        try:
            done, pending = await asyncio.wait(
                (send_task, receive_task), return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                _ = task.cancel()
            for task in done | pending:
                _ = await asyncio.gather(task, return_exceptions=True)
        finally:
            _ = self._connections.pop(connection_id, None)
            connection.subscriptions.clear()
            queues.close()
            for task in (send_task, receive_task):
                if not task.done():
                    _ = task.cancel()
            _ = await asyncio.gather(send_task, receive_task, return_exceptions=True)
            self._tasks.difference_update((send_task, receive_task))
            await close_socket(socket)

    def revoke(self, project_id: str) -> None:
        """End every connection of a project; their unfinished commands are cancelled."""
        for connection in tuple(self._connections.values()):
            if connection.principal.project_id == project_id:
                connection.queues.close()

    def publish_event(
        self, event: EventDelta, *, project_id: str, session_id: str | None,
    ) -> int:
        """Queue a project event or a session event for its admitted subscribers."""
        return self._broadcast(encode_event(event), project_id, session_id)

    def publish_notice(self, method: str, *, project_id: str) -> int:
        """Tell the project's clients to read something again. It has no place in history."""
        return self._broadcast(encode_notice(method), project_id, None)

    def _broadcast(self, text: str, project_id: str, session_id: str | None) -> int:
        sent = 0
        for connection in tuple(self._connections.values()):
            if connection.principal.project_id != project_id:
                continue
            if session_id is not None and session_id not in connection.subscriptions:
                continue
            if connection.queues.offer_control(OutboundFrame.control(text)):
                sent += 1
        return sent

    def publish_pty(self, frame: bytes | PtyFrame, *, project_id: str | None = None) -> int:
        raw = encode_pty_frame(frame) if isinstance(frame, PtyFrame) else frame
        sent = 0
        for connection in tuple(self._connections.values()):
            if project_id is not None and connection.principal.project_id != project_id:
                continue
            if self._authenticate is not None and (
                not isinstance(frame, PtyFrame) or connection.active_pty != frame.pty_id
            ):
                continue
            if connection.queues.offer_pty(OutboundFrame.pty(raw)):
                sent += 1
        return sent

    def publish_resync(self, reason: str, *, project_id: str | None = None) -> int:
        """Ask matching clients for a snapshot after a known history gap."""
        marked = 0
        for connection in tuple(self._connections.values()):
            if project_id is None or connection.principal.project_id == project_id:
                connection.queues.request_resync(reason)
                marked += 1
        return marked


_default_gateway: WsGateway | None = None


def configure_default(gateway: WsGateway) -> None:
    """Install the process-wide gateway used by the module-level ``serve``."""
    global _default_gateway  # noqa: PLW0603
    _default_gateway = gateway


async def serve(socket: WebSocketPort, principal: Principal) -> None:
    """Serve one socket with the process-wide gateway, if it was configured."""
    gateway = _default_gateway if _default_gateway is not None else WsGateway()
    await gateway.serve(socket, principal)


__all__ = [
    "BoundedFrameQueues",
    "ConnectionStats",
    "Frame",
    "FrameKind",
    "LOOPBACK_ORIGINS",
    "OutboundFrame",
    "PtyInputSink",
    "WebSocketPort",
    "WsGateway",
    "configure_default",
    "serve",
]
