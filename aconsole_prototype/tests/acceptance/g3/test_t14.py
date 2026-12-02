"""T14: bind binary PTY input to the current writer tab.

The test drives the same router from two directions. ``dispatch`` proves the
raw P01 path: INPUT is decoded, the PTY is resolved in server context, and only
the tab that currently owns the writer reaches the terminal queue. The final
scenario puts the router behind W01: clients A and B send the identical binary
frame, only A changes the process input, B receives a refusal, and both
connections stay alive. A completed A→B handoff reverses the decision without
changing the PTY UUID.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import msgspec
import pytest

from application.use_cases.read_app_snapshot import Principal
from contracts.pty_frame import PtyFrame, PtyFrameKind, encode_pty_frame
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.pty_input_router import (
    PtyInputRouter,
    PtyOwner,
)
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import WsGateway

_PROJECT = "prj_t14"
_PROJECT_B = "prj_t14_other"
_ORIGIN = "http://127.0.0.1"
_TOKEN = "token-t14"
_TAB_A = "tab_t14_a"
_TAB_B = "tab_t14_b"
_PTY = UUID("00112233-4455-6677-8899-aabbccddeeff")
_UNKNOWN_PTY = UUID("ffeeddcc-bbaa-9988-7766-554433221100")
_TIMEOUT = 2.0


class _ErrorData(msgspec.Struct, frozen=True, kw_only=True):
    details: dict[str, object]


class _ErrorObject(msgspec.Struct, frozen=True, kw_only=True):
    code: int
    data: _ErrorData


class _ErrorReply(msgspec.Struct, frozen=True, kw_only=True):
    id: int | None
    error: _ErrorObject


class _Terminal:
    """A server-side PTY directory with one all-or-nothing input queue."""

    def __init__(self, owner: PtyOwner, *, input_limit: int = 4096) -> None:
        self.owner: PtyOwner = owner
        self.input_limit: int = input_limit
        self.writes: list[tuple[Principal, UUID, bytes]] = []
        self.queued: bytearray = bytearray()

    def owner_of(self, pty_id: UUID) -> PtyOwner | None:
        return self.owner if pty_id == _PTY else None

    async def write_for_writer(
        self,
        principal: Principal,
        pty_id: UUID,
        payload: bytes,
    ) -> None:
        if len(self.queued) + len(payload) > self.input_limit:
            raise RuntimeError("PTY input queue is full")
        self.queued.extend(payload)
        self.writes.append((principal, pty_id, payload))


class _FakeSocket:
    """One WebSocket with a receive inbox and a sent transcript."""

    def __init__(self) -> None:
        self.origin: str = _ORIGIN
        self.token: str = _TOKEN
        self.sent: list[str | bytes] = []
        self.closed: bool = False
        self._inbox: asyncio.Queue[str | bytes | None] = asyncio.Queue()

    async def receive(self) -> str | bytes | None:
        return await self._inbox.get()

    async def send_text(self, text: str) -> None:
        self.sent.append(text)

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def close(self) -> None:
        self.closed = True

    def push_bytes(self, data: bytes) -> None:
        self._inbox.put_nowait(data)

    def push_disconnect(self) -> None:
        self._inbox.put_nowait(None)


def _frame(pty_id: UUID = _PTY, payload: bytes = b"ls\n") -> bytes:
    return encode_pty_frame(PtyFrame(PtyFrameKind.INPUT, pty_id, payload))


def _principal(tab_id: str, project_id: str = _PROJECT) -> Principal:
    return Principal(project_id=project_id, tab_id=tab_id)


def test_only_the_current_writer_reaches_the_input_queue() -> None:
    asyncio.run(_dispatch_matrix())


async def _dispatch_matrix() -> None:
    terminal = _Terminal(PtyOwner(_PROJECT, _TAB_A))
    router = PtyInputRouter(terminal)
    owner = _principal(_TAB_A)
    contender = _principal(_TAB_B)

    await router.dispatch(owner, _frame(payload=b"ls\n"))
    assert terminal.writes == [(owner, _PTY, b"ls\n")]
    accepted = bytes(terminal.queued)

    with pytest.raises(AconsoleError) as foreign_writer:
        await router.dispatch(contender, _frame(payload=b"ls\n"))
    assert foreign_writer.value.code == ErrorCode.WORKTREE_BUSY
    assert foreign_writer.value.category == ErrorCategory.DOMAIN
    assert foreign_writer.value.details["check"] == "writer"
    assert foreign_writer.value.details["owner_tab_id"] == _TAB_A
    assert terminal.writes == [(owner, _PTY, b"ls\n")]
    assert bytes(terminal.queued) == accepted

    output_tag = encode_pty_frame(PtyFrame(PtyFrameKind.OUTPUT, _PTY, b"output"))
    with pytest.raises(AconsoleError) as wrong_kind:
        await router.dispatch(owner, output_tag)
    assert wrong_kind.value.code == ErrorCode.INVALID_PARAMS
    assert wrong_kind.value.details["check"] == "frame"
    assert bytes(terminal.queued) == accepted

    with pytest.raises(AconsoleError) as unknown:
        await router.dispatch(owner, _frame(pty_id=_UNKNOWN_PTY, payload=b"x"))
    assert unknown.value.code == ErrorCode.INVALID_PARAMS
    assert unknown.value.details["check"] == "pty_id"
    assert terminal.writes == [(owner, _PTY, b"ls\n")]

    foreign_project = _principal(_TAB_A, project_id=_PROJECT_B)
    with pytest.raises(AconsoleError) as foreign_scope:
        await router.dispatch(foreign_project, _frame(payload=b"x"))
    assert foreign_scope.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert foreign_scope.value.category == ErrorCategory.SECURITY
    assert foreign_scope.value.details["check"] == "project"

    oversized = bytes((int(PtyFrameKind.INPUT),)) + _PTY.bytes + b"x" * (32 * 1024 + 1)
    with pytest.raises(AconsoleError) as too_large:
        await router.dispatch(owner, oversized)
    assert too_large.value.code == ErrorCode.INVALID_PARAMS
    assert too_large.value.details["check"] == "frame"
    assert bytes(terminal.queued) == accepted


def test_handoff_moves_the_input_right_without_changing_the_pty_uuid() -> None:
    asyncio.run(_handoff_changes_the_writer())


async def _handoff_changes_the_writer() -> None:
    terminal = _Terminal(PtyOwner(_PROJECT, _TAB_A))
    router = PtyInputRouter(terminal)
    tab_a = _principal(_TAB_A)
    tab_b = _principal(_TAB_B)

    await router.dispatch(tab_a, _frame(payload=b"a"))
    terminal.owner = PtyOwner(_PROJECT, _TAB_B)

    with pytest.raises(AconsoleError) as stale:
        await router.dispatch(tab_a, _frame(payload=b"b"))
    assert stale.value.code == ErrorCode.WORKTREE_BUSY
    assert stale.value.details["owner_tab_id"] == _TAB_B

    await router.dispatch(tab_b, _frame(payload=b"b"))
    assert [write[0].tab_id for write in terminal.writes] == [_TAB_A, _TAB_B]
    assert [write[2] for write in terminal.writes] == [b"a", b"b"]
    assert bytes(terminal.queued) == b"ab"


def test_no_active_writer_is_refused_before_the_queue() -> None:
    asyncio.run(_writer_required())


async def _writer_required() -> None:
    terminal = _Terminal(PtyOwner(_PROJECT, None))
    router = PtyInputRouter(terminal)

    with pytest.raises(AconsoleError) as no_writer:
        await router.dispatch(_principal(_TAB_A), _frame(payload=b"x"))
    assert no_writer.value.code == ErrorCode.WORKTREE_BUSY
    assert no_writer.value.details["owner_tab_id"] is None
    assert terminal.writes == []
    assert terminal.queued == b""


def test_input_overflow_is_refused_without_a_partial_write() -> None:
    asyncio.run(_overflow_is_atomic())


async def _overflow_is_atomic() -> None:
    terminal = _Terminal(PtyOwner(_PROJECT, _TAB_A), input_limit=4)
    router = PtyInputRouter(terminal)
    tab_a = _principal(_TAB_A)

    await router.dispatch(tab_a, _frame(payload=b"ab"))
    with pytest.raises(AconsoleError) as full:
        await router.dispatch(tab_a, _frame(payload=b"cde"))
    assert full.value.code == ErrorCode.SERVER_BUSY
    assert full.value.category == ErrorCategory.INFRA
    assert full.value.retryable
    assert full.value.details["check"] == "pty_input"
    assert terminal.writes == [(tab_a, _PTY, b"ab")]
    assert bytes(terminal.queued) == b"ab"


def test_two_websocket_clients_send_the_same_frame_but_only_owner_writes() -> None:
    asyncio.run(_two_clients())


async def _two_clients() -> None:
    terminal = _Terminal(PtyOwner(_PROJECT, _TAB_A))
    router = PtyInputRouter(terminal)
    gateway = WsGateway(
        RpcRouter(),
        allowed_origins={_ORIGIN},
        pty_input=router,
    )
    socket_a = _FakeSocket()
    socket_b = _FakeSocket()
    tab_a = _principal(_TAB_A)
    tab_b = _principal(_TAB_B)
    task_a = asyncio.create_task(gateway.serve(socket_a, tab_a))
    task_b = asyncio.create_task(gateway.serve(socket_b, tab_b))
    try:
        await _until(lambda: gateway.connection_count == 2)
        identical = _frame(payload=b"same\n")

        socket_a.push_bytes(identical)
        socket_b.push_bytes(identical)
        await _until(lambda: terminal.writes)
        assert terminal.writes == [(tab_a, _PTY, b"same\n")]
        assert bytes(terminal.queued) == b"same\n"
        assert _texts(socket_a) == []

        await _until(lambda: _texts(socket_b))
        refusal = msgspec.json.decode(_texts(socket_b)[0], type=_ErrorReply)
        assert refusal.id is None
        assert refusal.error.code == int(ErrorCode.WORKTREE_BUSY)
        assert refusal.error.data.details["check"] == "writer"
        assert gateway.connection_count == 2
        assert not socket_a.closed
        assert not socket_b.closed

        terminal.owner = PtyOwner(_PROJECT, _TAB_B)
        socket_a.push_bytes(identical)
        socket_b.push_bytes(identical)
        await _until(lambda: len(terminal.writes) == 2)
        await _until(lambda: len(_texts(socket_a)) == 1)
        assert [write[0].tab_id for write in terminal.writes] == [_TAB_A, _TAB_B]
        stale = msgspec.json.decode(_texts(socket_a)[0], type=_ErrorReply)
        assert stale.error.code == int(ErrorCode.WORKTREE_BUSY)
        assert gateway.connection_count == 2
        assert bytes(terminal.queued) == b"same\nsame\n"
    finally:
        socket_a.push_disconnect()
        socket_b.push_disconnect()
        _ = await asyncio.gather(task_a, task_b, return_exceptions=True)


async def _until(predicate: object) -> None:
    check = predicate
    assert callable(check)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _TIMEOUT
    while not check():
        if loop.time() > deadline:
            raise AssertionError("condition was not reached before the timeout")
        await asyncio.sleep(0.005)


def _texts(socket: _FakeSocket) -> list[str]:
    return [item for item in socket.sent if isinstance(item, str)]
