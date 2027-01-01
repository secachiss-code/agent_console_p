"""Small HTTP request/response helpers for the E0 loopback listener.

The listener answers health and snapshot before a WebSocket upgrade. These
helpers parse just the request line and headers, bound the header block, and
write one complete response with an explicit length.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import TypeGuard
from urllib.parse import unquote

import msgspec

from bootstrap import loopback_limits as limits
from bootstrap.loopback_limits import drain

MAX_HEADERS = 16 * 1024
_POLICY = "; ".join((
    "default-src 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:", "font-src 'self' data:",
    "connect-src 'self' ws://127.0.0.1:* ws://localhost:*", "manifest-src 'self'",
    "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'"))
"""The client needs its own files and its socket. Inline styles are how xterm draws colours."""
type ParsedRequest = tuple[str, str, dict[str, str]]

_CONTENT_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".mjs": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
    ".wasm": "application/wasm",
    ".webmanifest": "application/manifest+json",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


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
    """Read one HTTP request head in time. The body is never part of E0 GET."""
    try:
        async with asyncio.timeout(limits.HEADERS_S):
            raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError:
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
    *,
    content_type: str = "text/plain; charset=utf-8",
    cookie: str | None = None,
) -> None:
    # The client is rebuilt in place: a browser must ask again instead of showing an old build.
    extra_headers = f"Cache-Control: no-store\r\nSet-Cookie: {cookie}\r\n" if cookie \
        else "Cache-Control: no-cache\r\n"
    head = (
        f"HTTP/1.1 {status.value} {status.phrase}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"X-Content-Type-Options: nosniff\r\nConnection: close\r\n{extra_headers}"
        f"Content-Security-Policy: {_POLICY}\r\nX-Frame-Options: DENY\r\n"
        "Referrer-Policy: no-referrer\r\nCross-Origin-Resource-Policy: same-origin\r\n\r\n"
    ).encode("ascii")
    writer.write(head + body)
    await drain(writer)


def resolve_static(root: Path, target: str) -> Path | None:
    """Resolve one URL path inside ``root`` or return ``None`` when absent."""
    resolved_root = root.resolve()
    decoded = unquote(target)
    if "\x00" in decoded or "\\" in decoded:
        return None
    relative = decoded.lstrip("/")
    if relative == "":
        relative = "index.html"
    candidate = (resolved_root / relative).resolve()
    if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
        return None
    return candidate


def static_document(root: Path, target: str) -> tuple[bytes, str] | None:
    """Read one static file and return its body and response content type."""
    path = resolve_static(root, target)
    if path is None:
        return None
    try:
        body = path.read_bytes()
    except OSError:
        return None
    suffix = path.suffix.lower()
    return (body, _CONTENT_TYPES.get(suffix, "application/octet-stream"))


async def respond_json(
    writer: asyncio.StreamWriter, value: object, *, cookie: str | None = None,
) -> None:
    try:
        body = msgspec.json.encode(value)
        status = HTTPStatus.OK
    except TypeError, ValueError:
        body = b"{}"
        status = HTTPStatus.INTERNAL_SERVER_ERROR
    await respond(writer, status, body, content_type="application/json", cookie=cookie)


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
    "resolve_static",
    "respond",
    "respond_json",
    "static_document",
]
