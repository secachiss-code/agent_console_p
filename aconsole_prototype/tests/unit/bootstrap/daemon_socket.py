"""A small browser for tests: one WebSocket to a real daemon on loopback."""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
from typing import final

import msgspec


def cookie(port: int) -> str:
    """Load the page data like the browser does and keep the credential."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", "/bootstrap", headers={"Sec-Fetch-Site": "same-origin"})
    reply = connection.getresponse()
    _ = reply.read()
    connection.close()
    return (reply.getheader("Set-Cookie") or "").split(";")[0]


@final
class DaemonSocket:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._next = 0
        self.hello: dict[str, object] = {}
        self.notices: list[dict[str, object]] = []

    @classmethod
    async def connect(
        cls, port: int, credential: str, project: str, epoch: str = "",
    ) -> DaemonSocket | int:
        """The open socket, or the HTTP status of the refusal."""
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        key = base64.b64encode(b"0123456789abcdef").decode("ascii")
        writer.write((
            f"GET /ws?project_id={project}&epoch={epoch} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"Cookie: {credential}\r\n\r\n").encode("ascii"))
        header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        status = int(header.split()[1])
        if status != 101:
            writer.close()
            return status
        socket = cls(reader, writer)
        socket.hello = await socket._text() or {}
        return socket

    async def call(self, method: str, **params: object) -> dict[str, object]:
        """The whole reply, with ``result`` or ``error``."""
        self._next += 1
        self._send(1, json.dumps({"jsonrpc": "2.0", "id": self._next, "method": method,
                                  "params": params}).encode())
        while (message := await self._text()) is not None:
            if message.get("id") == self._next:
                return message
            self.notices.append(message)
        raise ConnectionResetError(method)

    async def ended(self) -> bool:
        """Whether the daemon ends the connection soon."""
        async with asyncio.timeout(5):
            while await self._text() is not None:
                pass
        return True

    def close(self) -> None:
        self._writer.close()

    def _send(self, opcode: int, payload: bytes) -> None:
        size = len(payload)
        head = bytes((0x80 | opcode, 0x80 | size)) if size < 126 else \
            bytes((0x80 | opcode, 0x80 | 126)) + size.to_bytes(2, "big")
        self._writer.write(head + bytes(4) + payload)

    async def _text(self) -> dict[str, object] | None:
        while True:
            try:
                first, second = await asyncio.wait_for(self._reader.readexactly(2), 10)
                size = second & 0x7F
                if size > 125:
                    size = int.from_bytes(
                        await self._reader.readexactly(2 if size == 126 else 8), "big")
                payload = await self._reader.readexactly(size)
            except (asyncio.IncompleteReadError, ConnectionError):
                return None
            opcode = first & 0x0F
            if opcode == 8:
                return None
            if opcode == 1:
                return msgspec.json.decode(payload, type=dict[str, object])
