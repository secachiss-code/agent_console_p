"""Ports consumed by the WebSocket gateway."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal

type PtyInputSink = Callable[[Principal, UUID, bytes], object | Awaitable[object]]


class WebSocketPort(Protocol):
    """The small surface the gateway needs from one WebSocket.

    A transport adapter reads Origin and token during the handshake and passes
    the confirmed ``Principal`` to ``serve``. ``receive`` returns ``str`` for
    text, ``bytes`` for binary, and ``None`` after the peer disconnects.
    """

    async def receive(self) -> str | bytes | None: ...

    async def send_text(self, text: str) -> None: ...

    async def send_bytes(self, data: bytes) -> None: ...

    async def close(self) -> None: ...
