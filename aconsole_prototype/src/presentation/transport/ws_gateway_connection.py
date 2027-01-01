"""Own the two tasks and two queues of one admitted WebSocket connection."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal
from contracts.pty_frame import (
    MAX_PAYLOAD_BYTES,
    PtyFrame,
    PtyFrameKind,
    decode_pty_frame,
    encode_pty_frame,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from presentation.transport.rpc_decoder import RpcDecodeError, RpcId, RpcRequest, decode_rpc
from presentation.transport.rpc_router import RpcReply, RpcRouter
from presentation.transport.ws_frame_queue import BoundedFrameQueues
from presentation.transport.ws_gateway_dto import (
    ConnectionStats,
    OutboundFrame,
    PtySubscription,
    StreamSubscription,
)
from presentation.transport.ws_gateway_protocol import PtyInputSink, WebSocketPort
from presentation.transport.ws_gateway_wire import (
    encode_decode_error,
    encode_reply,
    encode_resync,
)


class Connection:
    def __init__(
        self,
        socket: WebSocketPort,
        principal: Principal,
        queues: BoundedFrameQueues,
        router: RpcRouter,
        pty_input: PtyInputSink | None,
        scoped_pty: bool = False,
    ) -> None:
        self.socket: WebSocketPort = socket
        self.principal: Principal = principal
        self.queues: BoundedFrameQueues = queues
        self.router: RpcRouter = router
        self.pty_input: PtyInputSink | None = pty_input
        self.subscriptions: set[str] = set()
        self.active_pty: UUID | None = None
        self._scoped_pty: bool = scoped_pty
        self._control: set[asyncio.Task[None]] = set()

    def stats(self) -> ConnectionStats:
        return ConnectionStats(
            project_id=self.principal.project_id,
            control_depth=self.queues.control_depth,
            pty_depth=self.queues.pty_depth,
            dropped_pty_frames=self.queues.dropped_pty_frames,
            resync_required=self.queues.resync_required,
            closed=self.queues.closed,
        )

    async def send_loop(self) -> None:
        """Drain both queues on one task, one frame at a time."""
        while not self.queues.closed:
            frame = await self.queues.next(self._announce_resync_once)
            if frame is None:
                return
            try:
                if frame.is_pty:
                    await self.socket.send_bytes(_bytes_of(frame))
                else:
                    await self.socket.send_text(_text_of(frame))
            except asyncio.CancelledError:
                raise
            except ConnectionError, OSError:
                self.queues.close()
                return

    def _announce_resync_once(self) -> None:
        reason = self.queues.resync_reason
        if reason is None or self.queues.control_depth >= self.queues.control_capacity:
            return
        frame = OutboundFrame.control(
            encode_resync(reason, self.queues.dropped_pty_frames),
        )
        if self.queues.offer_control(frame):
            self.queues.acknowledge_resync()

    async def receive_loop(self) -> None:
        try:
            await self._receive()
        finally:
            for task in tuple(self._control):
                _ = task.cancel()

    async def _receive(self) -> None:
        while not self.queues.closed:
            raw = await self.socket.receive()
            if raw is None:
                return
            if isinstance(raw, str):
                await self._handle_text(raw)
            else:
                await self._handle_binary(bytes(raw))

    async def _handle_text(self, text: str) -> None:
        decoded = decode_rpc(text.encode("utf-8", "surrogatepass"))
        if isinstance(decoded, RpcDecodeError):
            if not decoded.suppress_response:
                _ = self.queues.offer_control(
                    OutboundFrame.control(
                        encode_decode_error(decoded.code, decoded.request_id),
                    ),
                )
            return
        if self.router.is_control(decoded.method):
            task = asyncio.create_task(self._answer(decoded))
            self._control.add(task)
            task.add_done_callback(self._control.discard)
        else:
            await self._answer(decoded)

    async def _answer(self, decoded: RpcRequest) -> None:
        reply = await self.router.route(self.principal, decoded)
        if reply is not None:
            if reply.ok and isinstance(reply.result, StreamSubscription):
                self.subscriptions.add(reply.result.session_id)
            if reply.ok and isinstance(reply.result, PtySubscription):
                self._subscribe_terminal(reply.request_id, reply.result)
            else:
                _ = self.queues.offer_control(OutboundFrame.control(encode_reply(reply)))

    def _subscribe_terminal(self, request_id: RpcId, subscription: PtySubscription) -> None:
        self.active_pty = subscription.pty_id
        reply = RpcReply(request_id, result={"pty_id": str(self.active_pty)})
        _ = self.queues.offer_control(OutboundFrame.control(encode_reply(reply)))
        for off in range(0, len(subscription.history), MAX_PAYLOAD_BYTES):
            packet = encode_pty_frame(PtyFrame(
                PtyFrameKind.OUTPUT, self.active_pty,
                subscription.history[off:off + MAX_PAYLOAD_BYTES],
            ))
            _ = self.queues.offer_pty(OutboundFrame.pty(packet))

    async def _handle_binary(self, raw: bytes) -> None:
        try:
            frame = decode_pty_frame(raw, expected=PtyFrameKind.INPUT)
        except ValueError:
            _ = self.queues.offer_control(
                OutboundFrame.control(encode_decode_error(ErrorCode.INVALID_PARAMS, None)),
            )
            return
        if self._scoped_pty and frame.pty_id != self.active_pty:
            return
        if self.pty_input is not None:
            try:
                _ = await _deliver_pty_input(self.pty_input, self.principal, frame)
            except AconsoleError as error:
                _ = self.queues.offer_control(
                    OutboundFrame.control(
                        encode_reply(RpcReply(request_id=None, error=error)),
                    ),
                )


async def _deliver_pty_input(
    sink: PtyInputSink,
    principal: Principal,
    frame: PtyFrame,
) -> object:
    writer = getattr(sink, "write_for_writer", None)
    if callable(writer):
        value = writer(principal, frame.pty_id, frame.payload)
    else:
        value = sink(principal, frame.pty_id, frame.payload)
    if inspect.isawaitable(value):
        return await _await(value)
    return value


async def _await(value: Awaitable[object]) -> object:
    return await value


def _text_of(frame: OutboundFrame) -> str:
    if not isinstance(frame.data, str):
        raise TypeError("A text frame holds bytes")
    return frame.data


def _bytes_of(frame: OutboundFrame) -> bytes:
    if not isinstance(frame.data, bytes):
        raise TypeError("A binary frame holds text")
    return frame.data
