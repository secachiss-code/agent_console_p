"""T15: publish an Ingest refusal without stopping E0 or the WS transport.

The test starts a real daemon through B01, occupies the requested Ingest port,
and proves a late WebSocket tab still receives E0's snapshot with a safe Ingest
reason. A separate consumer returns before readiness, and a later successful
start replaces the reason. The launch guard is checked with both a hook-required
and a native-only profile; only the first is refused before any PTY is created.
"""

from __future__ import annotations

import asyncio
import base64
import http.client
from pathlib import Path

import msgspec
import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer
from bootstrap.e0_runtime import E0Runtime
from bootstrap.ingest_lifecycle import (
    FeatureState,
    IngestConfig,
    IngestContext,
    ProfilePolicy,
    current_ingest_status,
    ensure_profile_can_launch,
    start_ingest,
    stop_ingest,
)
from bootstrap.loopback_http import bound_address
from contracts.snapshot_dto import SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import WsGateway

_PROJECT = "prj_t15"
_ORIGIN = "http://127.0.0.1"
_TOKEN = "token-t15"
_REQUEST_ID = 15
_TIMEOUT = 2.0


class _SnapshotParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str


class _FeatureDoc(msgspec.Struct, frozen=True, kw_only=True):
    state: str
    status: str
    available: bool
    reason: str | None = None
    message: str | None = None


class _AppSnapshotDoc(msgspec.Struct, frozen=True, kw_only=True):
    seq: int
    sessions: list[object]
    nodes: list[object]


class _SnapshotDoc(msgspec.Struct, frozen=True, kw_only=True):
    epoch: str
    snapshot: _AppSnapshotDoc
    features: dict[str, _FeatureDoc]


class _RpcReply(msgspec.Struct, frozen=True, kw_only=True):
    jsonrpc: str
    id: int
    result: _SnapshotDoc


class _SnapshotSource:
    def __init__(self) -> None:
        self.runtime: E0Runtime | None = None

    async def __call__(self, principal: Principal, params: object) -> SnapshotEnvelope:
        assert isinstance(params, _SnapshotParams)
        assert params.project_id == principal.project_id
        assert self.runtime is not None
        return self.runtime.snapshot()


class _ReadyConsumer:
    def __init__(self) -> None:
        self.finished: asyncio.Event = asyncio.Event()

    async def __call__(self, context: IngestContext) -> None:
        context.mark_ready()
        try:
            _ = await asyncio.Event().wait()
        finally:
            self.finished.set()


class _Pty:
    def __init__(self) -> None:
        self.starts: list[str] = []

    async def start(self, profile: ProfilePolicy) -> None:
        self.starts.append(profile.name)


def _assert_unavailable(feature: _FeatureDoc, reason: str) -> None:
    assert feature.state == "unavailable"
    assert feature.status == "unavailable"
    assert feature.available is False
    assert feature.reason == reason
    assert feature.message


def test_busy_port_keeps_e0_and_ws_available_and_a_late_tab_sees_the_reason(
    tmp_path: Path,
) -> None:
    asyncio.run(_busy_port(tmp_path))


def test_consumer_ending_before_readiness_is_unavailable_then_status_updates(
    tmp_path: Path,
) -> None:
    asyncio.run(_early_consumer(tmp_path))


def test_readiness_deadline_cleans_the_partial_listener(tmp_path: Path) -> None:
    asyncio.run(_deadline(tmp_path))


def test_hook_required_profile_is_refused_before_pty_but_native_only_starts(
    tmp_path: Path,
) -> None:
    asyncio.run(_profile_guard(tmp_path))


async def _busy_port(tmp_path: Path) -> None:
    blocker, port = await _occupy()
    source = _SnapshotSource()
    container, runtime = await _start_e0(tmp_path, source)
    try:
        status = await start_ingest(IngestConfig(port=port, deadline=0.5))

        assert status.state is FeatureState.UNAVAILABLE
        assert status.available is False
        assert status.reason == "ingest_port_in_use"
        assert status.message
        assert runtime.ready
        assert container.runtime is runtime
        assert runtime.health()["ready"] is True

        http_doc = await _http_snapshot(runtime.host, runtime.port)
        _assert_unavailable(http_doc.features["ingest"], "ingest_port_in_use")

        reader, writer = await _ws_connect(runtime.host, runtime.port)
        try:
            ws_doc = await _ws_snapshot(reader, writer)
        finally:
            writer.close()
            await writer.wait_closed()
        _assert_unavailable(ws_doc.features["ingest"], "ingest_port_in_use")

        blocker.close()
        await blocker.wait_closed()
        retry = await start_ingest(
            IngestConfig(port=port, deadline=0.5, consumer=_ReadyConsumer()),
        )
        assert retry.available is True
        assert retry.reason is None
        assert current_ingest_status().available is True

        later = await _http_snapshot(runtime.host, runtime.port)
        assert later.features["ingest"].available is True
        assert later.features["ingest"].reason is None
    finally:
        await stop_ingest()
        await container.aclose()
        blocker.close()
        await blocker.wait_closed()


async def _early_consumer(tmp_path: Path) -> None:
    source = _SnapshotSource()
    container, runtime = await _start_e0(tmp_path, source)
    try:
        status = await start_ingest(
            IngestConfig(
                port=0,
                readiness_timeout=0.5,
                consumer=_stops_before_ready,
            ),
        )

        assert status.state is FeatureState.UNAVAILABLE
        assert status.reason == "ingest_stopped_before_ready"
        direct = msgspec.json.decode(
            msgspec.json.encode(runtime.snapshot()),
            type=_SnapshotDoc,
        )
        assert direct.features["ingest"].reason == status.reason

        reader, writer = await _ws_connect(runtime.host, runtime.port)
        try:
            ws_doc = await _ws_snapshot(reader, writer)
        finally:
            writer.close()
            await writer.wait_closed()
        _assert_unavailable(ws_doc.features["ingest"], "ingest_stopped_before_ready")

        consumer = _ReadyConsumer()
        retry = await start_ingest(
            IngestConfig(port=0, readiness_timeout=0.5, consumer=consumer),
        )
        assert retry.available is True
        assert retry.reason is None

        await stop_ingest()

        assert consumer.finished.is_set()
        assert current_ingest_status().state is FeatureState.STOPPED
    finally:
        await stop_ingest()
        await container.aclose()


async def _deadline(tmp_path: Path) -> None:
    source = _SnapshotSource()
    container, _runtime = await _start_e0(tmp_path, source)
    try:
        status = await start_ingest(
            IngestConfig(
                port=0,
                readiness_timeout=0.05,
                consumer=_never_ready,
            ),
        )

        assert status.state is FeatureState.UNAVAILABLE
        assert status.reason == "ingest_readiness_timeout"
        assert status.message
    finally:
        await stop_ingest()
        await container.aclose()


async def _profile_guard(tmp_path: Path) -> None:
    source = _SnapshotSource()
    container, _runtime = await _start_e0(tmp_path, source)
    pty = _Pty()
    native = ProfilePolicy.native_only("native-only")
    hook = ProfilePolicy.hook_required("hook-required")
    try:
        await stop_ingest()
        assert current_ingest_status().available is False

        with pytest.raises(AconsoleError) as refused:
            await _launch(hook, pty)
        assert refused.value.code == ErrorCode.POLICY_UNSUPPORTED
        assert refused.value.details["check"] == "ingest"
        assert refused.value.details["reason"] == "ingest_unavailable"
        assert pty.starts == []

        await _launch(native, pty)
        assert pty.starts == ["native-only"]

        ready = await start_ingest(
            IngestConfig(port=0, deadline=0.5, consumer=_ReadyConsumer()),
        )
        assert ready.available is True
        await _launch(hook, pty)
        assert pty.starts == ["native-only", "hook-required"]
    finally:
        await stop_ingest()
        await container.aclose()


async def _launch(profile: ProfilePolicy, pty: _Pty) -> None:
    ensure_profile_can_launch(profile)
    await pty.start(profile)


async def _start_e0(
    tmp_path: Path,
    source: _SnapshotSource,
) -> tuple[AppContainer, E0Runtime]:
    router = RpcRouter()
    router.register("app.snapshot", _SnapshotParams, source)
    gateway = WsGateway(router, allowed_origins={_ORIGIN})
    container = AppContainer.boot()
    runtime = await container.start_e0(
        AppConfig(settings_path=tmp_path / "settings.db", read_password=_password),
        gateway,
    )
    source.runtime = runtime
    return container, runtime


async def _occupy() -> tuple[asyncio.Server, int]:
    server = await asyncio.start_server(_close_client, "127.0.0.1", 0)
    _host, port = bound_address(server)
    return server, port


async def _close_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    del reader
    writer.close()
    await writer.wait_closed()


async def _stops_before_ready() -> None:
    return None


async def _never_ready() -> None:
    _ = await asyncio.Event().wait()


async def _http_snapshot(host: str, port: int) -> _SnapshotDoc:
    raw = await asyncio.to_thread(_blocking_get, host, port, "/snapshot")
    return msgspec.json.decode(raw, type=_SnapshotDoc)


def _blocking_get(host: str, port: int, path: str) -> bytes:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        assert response.status == 200
        return body
    finally:
        connection.close()


async def _ws_connect(
    host: str,
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection(host, port)
    key = base64.b64encode(b"0123456789abcdef").decode("ascii")
    request = (
        f"GET /ws?project_id={_PROJECT} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"Origin: {_ORIGIN}\r\n"
        f"X-Aconsole-Token: {_TOKEN}\r\n\r\n"
    )
    writer.write(request.encode("ascii"))
    await writer.drain()
    header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _TIMEOUT)
    assert b" 101 " in header
    return reader, writer


async def _ws_snapshot(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> _SnapshotDoc:
    request = msgspec.json.encode(
        {
            "jsonrpc": "2.0",
            "id": _REQUEST_ID,
            "method": "app.snapshot",
            "params": {"project_id": _PROJECT},
        },
    )
    writer.write(_client_frame(0x1, request))
    await writer.drain()
    while True:
        opcode, payload = await asyncio.wait_for(_read_frame(reader), _TIMEOUT)
        if opcode == 0x1:
            reply = msgspec.json.decode(payload, type=_RpcReply)
            assert reply.id == _REQUEST_ID
            return reply.result
        if opcode == 0x8:
            raise AssertionError("WS closed before the snapshot reply")


def _client_frame(opcode: int, payload: bytes) -> bytes:
    mask = b"\xaa\xbb\xcc\xdd"
    header = bytearray((0x80 | opcode,))
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length <= 0xFFFF:
        header.append(0x80 | 126)
        header.extend(length.to_bytes(2, "big"))
    else:
        header.append(0x80 | 127)
        header.extend(length.to_bytes(8, "big"))
    header.extend(mask)
    body = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
    return bytes(header) + body


async def _read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    first, second = await reader.readexactly(2)
    opcode = first & 0x0F
    length = second & 0x7F
    if length == 126:
        length = int.from_bytes(await reader.readexactly(2), "big")
    elif length == 127:
        length = int.from_bytes(await reader.readexactly(8), "big")
    payload = await reader.readexactly(length)
    return opcode, payload


def _password(_service: str, _account: str) -> str:
    return "t15-fixture-key"
