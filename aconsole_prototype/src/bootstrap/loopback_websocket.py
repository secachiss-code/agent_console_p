"""Adapt one loopback TCP stream to the WebSocketPort used by W01.

The E0 listener completes the RFC 6455 handshake and then hands this adapter
to ``WsGateway.serve``. The adapter exposes the confirmed Origin and bearer
token so admission can reuse T03 before any queue or task is created.
"""

from __future__ import annotations

import asyncio
from typing import override

from bootstrap import loopback_limits as limits
from presentation.transport.ws_gateway_protocol import WebSocketPort

MAX_MESSAGE_BYTES = 256 * 1024
_OP_CONTINUATION = 0x0
_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA


class LoopbackWebSocket(WebSocketPort):
    """One accepted WebSocket with a text or binary receive loop."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        origin: str,
        token: str,
    ) -> None:
        self.origin: str = origin
        self.token: str = token
        self._reader: asyncio.StreamReader = reader
        self._writer: asyncio.StreamWriter = writer
        self._send_lock: asyncio.Lock = asyncio.Lock()
        self._closed: bool = False

    @override
    async def receive(self) -> str | bytes | None:
        """Return one complete text/binary message, or ``None`` on close.

        A message may come in several frames, with control frames between them."""
        kind, parts = _OP_CONTINUATION, bytearray()
        while not self._closed:
            frame = await self._read_frame()
            if frame is None:
                return None
            final, opcode, payload = frame
            if opcode == _OP_CLOSE:
                await self.close()
                return None
            if opcode == _OP_PING:
                await self._send_frame(_OP_PONG, payload)
                continue
            if opcode == _OP_PONG:
                continue
            # A continuation needs a beginning, and a new message the end of the last one.
            begins = opcode in (_OP_TEXT, _OP_BINARY)
            if begins == (kind != _OP_CONTINUATION) or not (begins or opcode == _OP_CONTINUATION) \
                    or len(parts) + len(payload) > MAX_MESSAGE_BYTES:
                await self.close()
                return None
            kind = opcode if begins else kind
            parts += payload
            if not final:
                continue
            if kind == _OP_BINARY:
                return bytes(parts)
            try:
                return parts.decode("utf-8")
            except UnicodeDecodeError:
                await self.close()
                return None
        return None

    @override
    async def send_text(self, text: str) -> None:
        await self._send_frame(_OP_TEXT, text.encode("utf-8"))

    @override
    async def send_bytes(self, data: bytes) -> None:
        await self._send_frame(_OP_BINARY, data)

    @override
    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            # A blocked sender may hold the lock; the farewell is not worth its whole term.
            async with asyncio.timeout(limits.CLOSE_S):
                await self._send_frame(_OP_CLOSE, b"")
        except OSError:
            pass
        await limits.finish(self._writer)

    async def _read_frame(self) -> tuple[bool, int, bytes] | None:
        head = await self._readexactly(2)
        if head is None:
            return None
        first, second = head[0], head[1]
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            extended = await self._readexactly(2)
            if extended is None:
                return None
            length = int.from_bytes(extended, "big")
        elif length == 127:
            extended = await self._readexactly(8)
            if extended is None:
                return None
            length = int.from_bytes(extended, "big")
        if length > MAX_MESSAGE_BYTES:
            await self.close()
            return None
        if not masked:
            await self.close()
            return None
        mask = await self._readexactly(4)
        if mask is None:
            return None
        payload = await self._readexactly(length)
        if payload is None:
            return None
        return (bool(first & 0x80), opcode, _unmask(payload, mask))

    async def _readexactly(self, size: int) -> bytes | None:
        if size == 0:
            return b""
        try:
            return await self._reader.readexactly(size)
        except asyncio.IncompleteReadError, ConnectionError, OSError:
            return None

    async def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed and opcode != _OP_CLOSE:
            return
        header = bytearray((0x80 | opcode,))
        length = len(payload)
        if length < 126:
            header.append(length)
        elif length <= 0xFFFF:
            header.append(126)
            header.extend(length.to_bytes(2, "big"))
        else:
            header.append(127)
            header.extend(length.to_bytes(8, "big"))
        async with self._send_lock:
            self._writer.write(bytes(header) + payload)
            await limits.drain(self._writer)


def _unmask(payload: bytes, mask: bytes) -> bytes:
    size = len(payload)
    pattern = (mask * (size // 4 + 1))[:size]
    return (int.from_bytes(payload) ^ int.from_bytes(pattern)).to_bytes(size)


__all__ = ["LoopbackWebSocket"]
