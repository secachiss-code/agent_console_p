"""W01: one WS connection owns two bounded queues and one send loop.

The fast client receives its JSON-RPC snapshot while the slow client's PTY
send is blocked. The slow queue keeps only ``pty_capacity`` frames, drops the
oldest ones, and announces ``RESYNC_REQUIRED`` before continuing. A control
frame overflow closes that client instead. The last checks prove that a
foreign Origin is refused before registration and that a disconnected client
leaves neither a registration nor a task behind.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import TypeGuard, cast
from uuid import UUID

import msgspec

from application.use_cases.read_app_snapshot import Principal
from contracts.pty_frame import PtyFrame, PtyFrameKind, encode_pty_frame
from contracts.snapshot_dto import AppSnapshot, SessionSnapshot, SnapshotEnvelope
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import (
    BoundedFrameQueues,
    FrameKind,
    WsGateway,
)

_PROJECT_A = "prj_w01_a"
_ORIGIN = "http://127.0.0.1"
_FOREIGN_ORIGIN = "https://attacker.example"
_AUTH_VALUE = "token-w01"
_REQUEST_ID = 41
_SESSION_ID = "ses_w01"
_PTY_ID = UUID("00112233-4455-6677-8899-aabbccddeeff")


class _SnapshotParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str


class _Spy:
    def __init__(self) -> None:
        self.principals: list[Principal] = []

    async def __call__(self, principal: Principal, params: object) -> SnapshotEnvelope:
        assert isinstance(params, _SnapshotParams)
        self.principals.append(principal)
        return SnapshotEnvelope(
            epoch="epoch-w01",
            snapshot=AppSnapshot(
                seq=7,
                sessions=(
                    SessionSnapshot(
                        session_id=_SESSION_ID,
                        project_id=params.project_id,
                        title="W01",
                        status="active",
                    ),
                ),
                nodes=(),
            ),
        )


class _PtySink:
    def __init__(self) -> None:
        self.writes: list[tuple[Principal, UUID, bytes]] = []

    async def __call__(self, principal: Principal, pty_id: UUID, payload: bytes) -> None:
        self.writes.append((principal, pty_id, payload))


class _FakeSocket:
    """One WebSocket with an inbox, a sent transcript, and an optional block."""

    def __init__(
        self,
        origin: str = _ORIGIN,
        *,
        block_first_binary: bool = False,
    ) -> None:
        self.origin: str = origin
        self.token: str = _AUTH_VALUE
        self.sent: list[str | bytes] = []
        self.closed: bool = False
        self.blocked: asyncio.Event = asyncio.Event()
        self.release: asyncio.Event = asyncio.Event()
        self._block_first_binary: bool = block_first_binary
        self._inbox: asyncio.Queue[str | bytes | None] = asyncio.Queue()

    async def receive(self) -> str | bytes | None:
        return await self._inbox.get()

    async def send_text(self, text: str) -> None:
        self.sent.append(text)

    async def send_bytes(self, data: bytes) -> None:
        if self._block_first_binary and not self.blocked.is_set():
            self.blocked.set()
            _ = await self.release.wait()
        self.sent.append(data)

    async def close(self) -> None:
        self.closed = True

    def push_text(self, text: str) -> None:
        self._inbox.put_nowait(text)

    def push_bytes(self, data: bytes) -> None:
        self._inbox.put_nowait(data)

    def push_disconnect(self) -> None:
        self._inbox.put_nowait(None)


def test_pty_overflow_keeps_the_newest_frames_and_marks_resync() -> None:
    queues = BoundedFrameQueues(control_capacity=2, pty_capacity=3)

    for value in range(5):
        assert queues.offer_pty(bytes((value,)))
    assert queues.pty_depth == queues.pty_size == 3
    assert queues.dropped_pty_frames == 2
    assert queues.resync_required
    assert queues.resync_reason == "pty_overflow"

    frames = [queues.next_nowait() for _ in range(3)]
    assert [frame.kind for frame in frames if frame is not None] == [
        FrameKind.PTY,
        FrameKind.PTY,
        FrameKind.PTY,
    ]
    assert [frame.data for frame in frames if frame is not None] == [
        b"\x02",
        b"\x03",
        b"\x04",
    ]
    assert queues.next_nowait() is None


def test_control_overflow_closes_the_connection_and_drops_both_queues() -> None:
    queues = BoundedFrameQueues(control_capacity=2, pty_capacity=4)
    assert queues.offer_pty(b"pty")
    assert queues.offer_control("one")
    assert queues.offer_control("two")

    assert queues.offer_control("three") is False
    assert queues.closed
    assert queues.control_overflowed
    assert queues.pending == 0
    assert queues.next_nowait() is None


def test_foreign_origin_is_refused_before_registration_or_receive() -> None:
    asyncio.run(_foreign_origin_is_refused())


def test_fast_client_gets_its_snapshot_while_the_slow_one_is_bounded() -> None:
    asyncio.run(_fast_and_slow_clients())


def test_binary_input_reaches_the_owner_resolver() -> None:
    asyncio.run(_binary_input_is_routed())


async def _foreign_origin_is_refused() -> None:
    gateway = WsGateway(_router(_Spy()), allowed_origins={_ORIGIN})
    socket = _FakeSocket(origin=_FOREIGN_ORIGIN)

    await asyncio.wait_for(gateway.serve(socket, Principal(project_id=_PROJECT_A)), 5)

    assert socket.closed
    assert socket.sent == []
    assert gateway.connection_count == 0
    assert gateway.active_task_count == 0


async def _fast_and_slow_clients() -> None:
    spy = _Spy()
    gateway = WsGateway(
        _router(spy),
        allowed_origins={_ORIGIN},
        control_capacity=8,
        pty_capacity=4,
    )
    fast = _FakeSocket()
    slow = _FakeSocket(block_first_binary=True)
    fast_task = asyncio.create_task(gateway.serve(fast, Principal(project_id=_PROJECT_A)))
    slow_task = asyncio.create_task(gateway.serve(slow, Principal(project_id=_PROJECT_A)))
    try:
        _ = await _until(lambda: gateway.connection_count == 2)

        assert gateway.publish_pty(_pty_frame(b"first"), project_id=_PROJECT_A) >= 1
        _ = await _until(slow.blocked.is_set)
        for value in range(10):
            assert gateway.publish_pty(_pty_frame(bytes((65 + value,))), project_id=_PROJECT_A) >= 1

        slow_stats = max(gateway.connections, key=lambda item: item.dropped_pty_frames)
        assert slow_stats.project_id == _PROJECT_A
        assert slow_stats.pty_depth == 4
        assert slow_stats.dropped_pty_frames >= 1
        assert slow_stats.resync_required

        fast.push_text(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": _REQUEST_ID,
                    "method": "app.snapshot",
                    "params": {"project_id": _PROJECT_A},
                },
            ),
        )
        reply = await _until(lambda: _reply_with_id(fast, _REQUEST_ID))
        result = _object(reply["result"])
        snapshot = _object(result["snapshot"])
        sessions = cast("list[object]", snapshot["sessions"])
        assert result["epoch"] == "epoch-w01"
        assert snapshot["seq"] == 7
        assert _object(sessions[0])["session_id"] == _SESSION_ID
        assert spy.principals == [Principal(project_id=_PROJECT_A)]
        assert not fast_task.done()

        slow.release.set()
        resync = await _until(lambda: _text_with(slow, "RESYNC_REQUIRED"))
        params = _object(resync["params"])
        assert resync["method"] == "events.resync"
        assert params["code"] == -32001
        assert params["reason"] == "pty_overflow"
        assert cast("int", params["dropped_pty_frames"]) >= 1

        binary_frames = [item for item in slow.sent if isinstance(item, bytes)]
        assert len(binary_frames) <= 5
        assert binary_frames[0] == _pty_frame(b"first")

        fast.push_disconnect()
        slow.push_disconnect()
        _ = await asyncio.wait_for(asyncio.gather(fast_task, slow_task), 5)
        assert gateway.connection_count == 0
        assert gateway.active_task_count == 0
        assert fast.closed and slow.closed
    finally:
        fast.push_disconnect()
        slow.push_disconnect()
        for task in (fast_task, slow_task):
            if not task.done():
                _ = task.cancel()
        _ = await asyncio.gather(fast_task, slow_task, return_exceptions=True)


async def _binary_input_is_routed() -> None:
    sink = _PtySink()
    gateway = WsGateway(
        _router(_Spy()),
        allowed_origins={_ORIGIN},
        pty_input=sink,
    )
    socket = _FakeSocket()
    task = asyncio.create_task(gateway.serve(socket, Principal(project_id=_PROJECT_A)))
    try:
        _ = await _until(lambda: gateway.connection_count == 1)
        socket.push_bytes(
            encode_pty_frame(PtyFrame(PtyFrameKind.INPUT, _PTY_ID, b"ls\n")),
        )
        writes = await _until(lambda: sink.writes)
        assert writes == [(Principal(project_id=_PROJECT_A), _PTY_ID, b"ls\n")]

        socket.push_disconnect()
        _ = await asyncio.wait_for(task, 5)
        assert gateway.connection_count == 0
        assert gateway.active_task_count == 0
        assert socket.closed
    finally:
        socket.push_disconnect()
        if not task.done():
            _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)


def _router(handler: _Spy) -> RpcRouter:
    router = RpcRouter()
    router.register("app.snapshot", _SnapshotParams, handler)
    return router


def _pty_frame(payload: bytes) -> bytes:
    return encode_pty_frame(PtyFrame(PtyFrameKind.OUTPUT, _PTY_ID, payload))


def _texts(socket: _FakeSocket) -> list[str]:
    return [item for item in socket.sent if isinstance(item, str)]


def _reply_with_id(socket: _FakeSocket, request_id: int) -> dict[str, object] | None:
    for text in _texts(socket):
        value = _json_object(text)
        if value is not None and value.get("id") == request_id:
            return value
    return None


def _text_with(socket: _FakeSocket, needle: str) -> dict[str, object] | None:
    for text in _texts(socket):
        if needle in text:
            return _json_object(text)
    return None


def _json_object(text: str) -> dict[str, object] | None:
    value: object = cast("object", json.loads(text))
    if _is_object(value):
        return value
    return None


def _object(value: object) -> dict[str, object]:
    assert _is_object(value)
    return value


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


async def _until[T](probe: Callable[[], T | None], timeout: float = 5.0) -> T:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        value = probe()
        if value:
            return value
        await asyncio.sleep(0.001)
    raise AssertionError("condition was not reached before the deadline")
