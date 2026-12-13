"""What one loopback client may hold: a place, time to ask and time to read the answer.

The limits end only a stuck transfer. A hook that waits for a person's answer
and an idle WebSocket transfer nothing, so neither is ever cut off here.
"""

from __future__ import annotations

import asyncio

CONNECTIONS = 128
HEADERS_S = 10.0
BODY_S = 30.0
WRITE_S = 30.0
CLOSE_S = 2.0


async def drain(writer: asyncio.StreamWriter) -> None:
    """Wait until the client takes the data; drop a client that has stopped reading."""
    try:
        async with asyncio.timeout(WRITE_S):
            await writer.drain()
    except TimeoutError:
        writer.transport.abort()
        raise ConnectionAbortedError("The client stopped reading") from None


async def finish(writer: asyncio.StreamWriter) -> None:
    """Close after the written data is sent, or at once when the client does not take it."""
    if not writer.is_closing():
        writer.close()
    try:
        async with asyncio.timeout(CLOSE_S):
            await writer.wait_closed()
    except TimeoutError:
        writer.transport.abort()
    except OSError:
        return
