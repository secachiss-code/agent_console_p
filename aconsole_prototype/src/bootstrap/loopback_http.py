"""Small HTTP request/response helpers for the E0 loopback listener.

The listener answers health and snapshot before a WebSocket upgrade. These
helpers parse just the request line and headers, bound the header block, and
write one complete response with an explicit length.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from http import HTTPStatus
from typing import TypeGuard

import msgspec

MAX_HEADERS = 16 * 1024
type ParsedRequest = tuple[str, str, dict[str, str]]


def bound_address(server: asyncio.Server) -> tuple[str, int]:
    """Return the actual loopback host and port of ``server``."""
    sockets = server.sockets
    if not sockets:
        raise RuntimeError("E0 listener did not bind a socket")
    raw: object = sockets[0].getsockname()  # pyright: ignore[reportAny]
    if not _is_address(raw):
        raise RuntimeError("E0 listener returned an unexpected address")
    return (raw[0], raw[1])


async def read_request(reader: asyncio.StreamReader) -> ParsedRequest | None:
    """Read one HTTP request head. The body is never part of E0 GET."""
    try:
        raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError, asyncio.LimitOverrunError:
        return None
    try:
        lines = raw.decode("latin-1").split("\r\n")
    except UnicodeDecodeError:
        return None
    first = lines[0].split(" ")
    if len(first) < 2:
        return None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if line == "":
            break
        name, separator, value = line.partition(":")
        if separator != "":
            headers[name.strip().lower()] = value.strip()
    return (first[0], first[1], headers)


async def respond(
    writer: asyncio.StreamWriter,
    status: HTTPStatus,
    body: bytes,
) -> None:
    head = (
        f"HTTP/1.1 {status.value} {status.phrase}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    writer.write(head + body)
    await writer.drain()


async def respond_json(writer: asyncio.StreamWriter, value: object) -> None:
    try:
        body = msgspec.json.encode(value)
        status = HTTPStatus.OK
    except TypeError, ValueError:
        body = b"{}"
        status = HTTPStatus.INTERNAL_SERVER_ERROR
    head = (
        f"HTTP/1.1 {status.value} {status.phrase}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    writer.write(head + body)
    await writer.drain()


def first(values: Mapping[str, list[str]], name: str) -> str:
    found = values.get(name)
    if not found:
        return ""
    return found[0]


def _is_address(value: object) -> TypeGuard[tuple[str, int]]:
    return (
        isinstance(value, tuple)
        and len(value) >= 2  # pyright: ignore[reportUnknownArgumentType]
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


__all__ = [
    "MAX_HEADERS",
    "ParsedRequest",
    "bound_address",
    "first",
    "read_request",
    "respond",
    "respond_json",
]
