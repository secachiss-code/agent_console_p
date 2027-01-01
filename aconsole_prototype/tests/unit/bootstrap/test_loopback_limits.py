"""A stuck client gives its socket back; a waiting one is never cut off."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import final

import pytest

from bootstrap import loopback_limits as limits
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.loopback_gateway import LoopbackGateway
from bootstrap.loopback_websocket import LoopbackWebSocket
from core.tools.json_text_parser import JsonValue
from presentation.transport.ws_gateway import WsGateway

pytestmark = pytest.mark.thread_unsafe
_HOOK = "POST /hooks/approval HTTP/1.1\r\nX-Aconsole-Token: t\r\nContent-Length: {}\r\n\r\n"
_UPGRADE = (b"GET /ws?project_id=p&token=t HTTP/1.1\r\nUpgrade: websocket\r\n"
            b"Origin: http://127.0.0.1\r\nSec-WebSocket-Key: a\r\n\r\n")


@pytest.fixture(autouse=True)
def short(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HEADERS_S", "BODY_S", "WRITE_S", "CLOSE_S"):
        monkeypatch.setattr(limits, name, 0.2)


def _password(_service: str, _name: str) -> str:
    return ""


async def _gateway(tmp_path: Path) -> tuple[LoopbackGateway, int]:
    gateway = LoopbackGateway(WsGateway())
    endpoint = await gateway.start(AppConfig(
        settings_path=tmp_path / "settings.db", read_password=_password, port=0))
    return gateway, endpoint.port


@final
class _Client:
    """Keeps both ends of the stream: a forgotten writer would close the connection."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer


async def _ask(port: int, request: bytes) -> _Client:
    client = _Client(*await asyncio.open_connection("127.0.0.1", port))
    client.writer.write(request)
    await client.writer.drain()
    return client


def test_unfinished_requests_end_and_free_their_places(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(limits, "CONNECTIONS", 2)

    async def scenario() -> None:
        gateway, port = await _gateway(tmp_path)

        async def answer(_token: str, _event: dict[str, JsonValue]) -> Mapping[str, str]:
            return {}

        gateway.hook = answer
        headers = await _ask(port, b"GET /health HT")
        body = await _ask(port, _HOOK.format(50).encode() + b"{")
        await asyncio.sleep(0.05)
        refused = await _ask(port, b"")
        async with asyncio.timeout(5):
            assert await refused.reader.read() == b""
            assert await headers.reader.read() == b""
            assert b"400" in await body.reader.readline()
            _ = await body.reader.read()
        await asyncio.sleep(0.05)
        served = await _ask(port, b"GET /health HTTP/1.1\r\n\r\n")
        assert b"200" in await served.reader.readline()
        await gateway.aclose()

    asyncio.run(scenario())


def test_waiting_for_a_person_or_an_event_has_no_limit(tmp_path: Path) -> None:
    async def scenario() -> None:
        gateway, port = await _gateway(tmp_path)

        async def answer(_token: str, _event: dict[str, JsonValue]) -> Mapping[str, str]:
            await asyncio.sleep(0.8)
            return {"decision": "allow"}

        gateway.hook = answer
        hook = await _ask(port, _HOOK.format(2).encode() + b"{}")
        idle = await _ask(port, _UPGRADE)
        assert b"101" in await idle.reader.readline()
        _ = await idle.reader.readuntil(b"\r\n\r\n")
        assert b"allow" in await hook.reader.read()
        # After four terms of silence the socket still answers a ping.
        idle.writer.write(bytes((0x89, 0x80, 0, 0, 0, 0)))
        async with asyncio.timeout(5):
            assert await idle.reader.readexactly(2) == bytes((0x8A, 0))
            await gateway.aclose()

    asyncio.run(scenario())


def test_a_client_that_stops_reading_is_dropped() -> None:
    async def scenario() -> None:
        accepted: asyncio.Future[LoopbackWebSocket] = asyncio.get_running_loop().create_future()

        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            accepted.set_result(LoopbackWebSocket(reader, writer, origin="", token=""))

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        address: tuple[str, int] = server.sockets[0].getsockname()  # pyright: ignore[reportAny]
        with socket.create_connection(address):
            websocket = await accepted
            async with asyncio.timeout(5):
                with pytest.raises(ConnectionError):
                    for _ in range(200):
                        await websocket.send_bytes(b"x" * (1 << 20))
                await websocket.close()
                assert await websocket.receive() is None
        server.close()

    asyncio.run(scenario())


def test_closing_does_not_wait_for_a_blocked_client() -> None:
    async def scenario() -> None:
        accepted: asyncio.Future[asyncio.StreamWriter] = (
            asyncio.get_running_loop().create_future())

        async def serve(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            accepted.set_result(writer)

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        address: tuple[str, int] = server.sockets[0].getsockname()  # pyright: ignore[reportAny]
        with socket.create_connection(address):
            writer = await accepted
            writer.write(b"x" * (64 << 20))
            async with asyncio.timeout(2):
                await limits.finish(writer)
        server.close()

    asyncio.run(scenario())


def test_other_names_are_refused_and_answers_cannot_be_framed(tmp_path: Path) -> None:
    async def scenario() -> None:
        gateway = LoopbackGateway(WsGateway(), browser_access=BrowserAccess("p"))
        endpoint = await gateway.start(AppConfig(
            settings_path=tmp_path / "settings.db", read_password=_password, port=0))

        async def head(path: str, host: str) -> str:
            client = await _ask(endpoint.port,
                                f"GET {path} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
            return (await client.reader.read()).decode()

        for path in ("/health", "/snapshot", "/bootstrap", "/"):
            assert " 421 " in await head(path, "evil.example"), path
            assert " 421 " in await head(path, f"evil.example:{endpoint.port}"), path
        good = await head("/health", f"127.0.0.1:{endpoint.port}")
        assert " 200 " in good and "frame-ancestors 'none'" in good
        assert "X-Frame-Options: DENY" in good and "script-src 'self';" in good
        await gateway.aclose()

    asyncio.run(scenario())


def _frame(first: int, payload: bytes) -> bytes:
    mask = b"\x01\x02\x03\x04"
    size = len(payload)
    head = bytes((first, 0x80 | size)) if size < 126 else bytes((first, 0xFF)) + size.to_bytes(8)
    return head + mask + bytes(value ^ mask[index % 4] for index, value in enumerate(payload))


@pytest.mark.parametrize(("frames", "expected"), [
    ((_frame(0x81, b"whole"),), "whole"),
    ((_frame(0x01, "при".encode()[:3]), _frame(0x89, b"ping"), _frame(0x00, "при".encode()[3:]),
      _frame(0x80, b"vet")), "приvet"),
    ((_frame(0x02, b"\x00" * 130), _frame(0x80, b"\xff")), b"\x00" * 130 + b"\xff"),
    ((_frame(0x80, b"no beginning"),), None),
    ((_frame(0x01, b"a"), _frame(0x81, b"b")), None),
    ((_frame(0x01, b"a" * 200_000), _frame(0x80, b"b" * 200_000)), None),
])
def test_a_message_in_several_frames_comes_whole(
    frames: tuple[bytes, ...], expected: str | bytes | None,
) -> None:
    async def scenario() -> None:
        accepted: asyncio.Future[LoopbackWebSocket] = asyncio.get_running_loop().create_future()

        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            accepted.set_result(LoopbackWebSocket(reader, writer, origin="", token=""))

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        address: tuple[str, int] = server.sockets[0].getsockname()  # pyright: ignore[reportAny]
        client = _Client(*await asyncio.open_connection(*address))
        websocket = await accepted
        for frame in frames:
            client.writer.write(frame)
        async with asyncio.timeout(5):
            assert await websocket.receive() == expected
            await websocket.close()
        server.close()

    asyncio.run(scenario())
