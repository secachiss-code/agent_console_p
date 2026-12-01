"""T05: route a decoded JSON-RPC request through a typed method table.

The table binds ``app.snapshot`` to T04's use case through the params DTO.
Every assertion checks the same boundary: a request id survives both success
and error, an unregistered name never calls a handler, and a params DTO from
another project stops before the handler.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import final

import msgspec

from application.use_cases.read_app_snapshot import (
    Principal,
    ProjectStream,
    ReadAppSnapshot,
)
from contracts.snapshot_dto import NodeSnapshot, SessionSnapshot, SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.event_ring import EventRing
from presentation.transport.rpc_decoder import RpcRequest, decode_rpc
from presentation.transport.rpc_router import RpcReply, RpcRouter

_PROJECT_A = "prj_a"
_PROJECT_B = "prj_b"
_REQUEST_ID = 4


class AppSnapshotParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str


@dataclass(slots=True)
class _State:
    sessions: list[SessionSnapshot] = field(default_factory=list)
    nodes: list[NodeSnapshot] = field(default_factory=list)


@final
class _Reader:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def read_snapshot(self) -> tuple[list[SessionSnapshot], list[NodeSnapshot]]:
        return list(self._state.sessions), list(self._state.nodes)


@dataclass(frozen=True, slots=True)
class _Source:
    streams: dict[str, ProjectStream]
    readers: dict[str, _Reader]

    def stream_for(self, project_id: str) -> ProjectStream:
        return self.streams[project_id]

    def reader_for(self, project_id: str) -> _Reader:
        return self.readers[project_id]


class _Snapshot:
    """Real T04 use case plus a record of the principal it received."""

    def __init__(self, use_case: ReadAppSnapshot) -> None:
        self._use_case: ReadAppSnapshot = use_case
        self.principals: list[Principal] = []
        self.params: list[AppSnapshotParams] = []

    async def __call__(
        self, principal: Principal, params: object,
    ) -> SnapshotEnvelope:
        assert isinstance(params, AppSnapshotParams)
        self.principals.append(principal)
        self.params.append(params)
        return await self._use_case.execute(principal, params.project_id)


class _Spy:
    def __init__(self) -> None:
        self.calls: list[tuple[Principal, object]] = []

    async def __call__(self, principal: Principal, params: object) -> str:
        self.calls.append((principal, params))
        return "spy-result"


def test_app_snapshot_reaches_the_handler_with_the_confirmed_principal() -> None:
    asyncio.run(_app_snapshot_success())


def test_wrong_params_and_foreign_scope_stop_before_the_spy() -> None:
    asyncio.run(_guard_before_dispatch())


def test_unknown_method_does_not_call_the_spy_and_keeps_the_id() -> None:
    asyncio.run(_unknown_method())


def test_two_request_ids_cannot_swap_their_snapshots() -> None:
    asyncio.run(_correlated_replies())


def test_notification_returns_no_reply_but_still_runs() -> None:
    asyncio.run(_notification_has_no_reply())


def test_handler_error_keeps_the_request_id() -> None:
    asyncio.run(_handler_error_keeps_id())


async def _app_snapshot_success() -> None:
    use_case, stream = _use_case(_PROJECT_A, "ses_a1", "epoch-a")
    snapshot = _Snapshot(use_case)
    router = _router(snapshot)
    principal = Principal(project_id=_PROJECT_A)
    request = _snapshot_request(_REQUEST_ID, _PROJECT_A)

    reply = await router.route(principal, request)

    assert isinstance(reply, RpcReply)
    assert reply.request_id == reply.id == _REQUEST_ID
    assert reply.ok
    assert reply.error is None
    envelope = _envelope(reply)
    assert envelope.epoch == "epoch-a"
    assert envelope.snapshot.seq == stream.ring.latest_seq == 0
    assert [item.session_id for item in envelope.snapshot.sessions] == ["ses_a1"]
    assert all(item.project_id == _PROJECT_A for item in envelope.snapshot.sessions)
    assert snapshot.principals == [principal]
    assert snapshot.principals[0] is principal
    assert snapshot.params == [AppSnapshotParams(project_id=_PROJECT_A)]


async def _guard_before_dispatch() -> None:
    spy = _Spy()
    router = _router(spy)
    principal = Principal(project_id=_PROJECT_A)

    wrong = await router.route(principal, _raw_request(
        _REQUEST_ID,
        "app.snapshot",
        {"project_id": 17},
    ))
    foreign = await router.route(principal, _snapshot_request(_REQUEST_ID, _PROJECT_B))

    assert isinstance(wrong, RpcReply)
    assert wrong.request_id == _REQUEST_ID
    assert isinstance(wrong.error, AconsoleError)
    assert wrong.error.code == ErrorCode.INVALID_PARAMS
    assert wrong.error.category == ErrorCategory.VALIDATION
    assert wrong.error.details["check"] == "params"

    assert isinstance(foreign, RpcReply)
    assert foreign.request_id == _REQUEST_ID
    assert isinstance(foreign.error, AconsoleError)
    assert foreign.error.code == ErrorCode.INGEST_UNAUTHORIZED
    assert foreign.error.category == ErrorCategory.SECURITY
    assert foreign.error.details["check"] == "project"
    assert _PROJECT_B in foreign.error.message

    assert spy.calls == []


async def _unknown_method() -> None:
    spy = _Spy()
    router = _router(spy)
    principal = Principal(project_id=_PROJECT_A)
    request = RpcRequest(_REQUEST_ID, False, "app.unknown", None)

    reply = await router.route(principal, request)

    assert isinstance(reply, RpcReply)
    assert reply.request_id == _REQUEST_ID
    assert isinstance(reply.error, AconsoleError)
    assert reply.error.code == ErrorCode.METHOD_NOT_FOUND
    assert reply.error.category == ErrorCategory.VALIDATION
    assert reply.error.details["check"] == "method"
    assert spy.calls == []
    assert router.methods == ("app.snapshot",)


async def _correlated_replies() -> None:
    use_case_a, _ = _use_case(_PROJECT_A, "ses_a1", "epoch-a")
    use_case_b, _ = _use_case(_PROJECT_B, "ses_b1", "epoch-b")
    use_cases = {_PROJECT_A: use_case_a, _PROJECT_B: use_case_b}

    async def snapshot(
        principal: Principal, params: object,
    ) -> SnapshotEnvelope:
        assert isinstance(params, AppSnapshotParams)
        return await use_cases[params.project_id].execute(principal, params.project_id)

    router = RpcRouter()
    router.register("app.snapshot", AppSnapshotParams, snapshot)
    principal_a = Principal(project_id=_PROJECT_A)
    principal_b = Principal(project_id=_PROJECT_B)

    reply_a, reply_b = await asyncio.gather(
        router.route(principal_a, _snapshot_request(_REQUEST_ID, _PROJECT_A)),
        router.route(principal_b, _snapshot_request(_REQUEST_ID + 1, _PROJECT_B)),
    )

    assert isinstance(reply_a, RpcReply)
    assert isinstance(reply_b, RpcReply)
    assert reply_a.request_id == _REQUEST_ID
    assert reply_b.request_id == _REQUEST_ID + 1
    envelope_a = _envelope(reply_a)
    envelope_b = _envelope(reply_b)
    assert envelope_a.epoch == "epoch-a"
    assert envelope_b.epoch == "epoch-b"
    assert [item.session_id for item in envelope_a.snapshot.sessions] == ["ses_a1"]
    assert [item.session_id for item in envelope_b.snapshot.sessions] == ["ses_b1"]
    assert _PROJECT_B not in [item.project_id for item in envelope_a.snapshot.sessions]
    assert _PROJECT_A not in [item.project_id for item in envelope_b.snapshot.sessions]


async def _notification_has_no_reply() -> None:
    spy = _Spy()
    router = _router(spy)
    principal = Principal(project_id=_PROJECT_A)
    request = _raw_request(None, "app.snapshot", {"project_id": _PROJECT_A}, notification=True)

    reply = await router.route(principal, request)

    assert reply is None
    assert len(spy.calls) == 1
    assert spy.calls[0][1] == AppSnapshotParams(project_id=_PROJECT_A)

    bad = _raw_request(None, "app.snapshot", {"project_id": 17}, notification=True)
    assert await router.route(principal, bad) is None
    assert len(spy.calls) == 1


async def _handler_error_keeps_id() -> None:
    def fail(_principal: Principal, _params: object) -> str:
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message="handler refused the call",
            details={"check": "handler"},
        )

    router = RpcRouter()
    router.register("app.snapshot", AppSnapshotParams, fail)
    principal = Principal(project_id=_PROJECT_A)

    reply = await router.route(principal, _snapshot_request(_REQUEST_ID, _PROJECT_A))

    assert isinstance(reply, RpcReply)
    assert reply.request_id == _REQUEST_ID
    assert isinstance(reply.error, AconsoleError)
    assert reply.error.code == ErrorCode.SCOPE_VIOLATION
    assert reply.error.details["check"] == "handler"
    assert reply.result is None


def _router(handler: object) -> RpcRouter:
    assert callable(handler)
    router = RpcRouter()
    router.register("app.snapshot", AppSnapshotParams, handler)
    return router


def _use_case(
    project_id: str, session_id: str, epoch: str,
) -> tuple[ReadAppSnapshot, ProjectStream]:
    ring = EventRing(capacity=8, byte_capacity=4096)
    stream = ProjectStream(project_id=project_id, epoch=epoch, ring=ring)
    reader = _Reader(_State(sessions=[_session(session_id, project_id)]))
    source = _Source({project_id: stream}, {project_id: reader})
    return ReadAppSnapshot(source), stream


def _session(session_id: str, project_id: str) -> SessionSnapshot:
    return SessionSnapshot(
        session_id=session_id,
        project_id=project_id,
        title=session_id,
        status="active",
    )


def _snapshot_request(request_id: int, project_id: str) -> RpcRequest:
    return _raw_request(request_id, "app.snapshot", {"project_id": project_id})


def _raw_request(
    request_id: int | None,
    method: str,
    params: object,
    *,
    notification: bool = False,
) -> RpcRequest:
    payload: dict[str, object] = {"jsonrpc": "2.0", "method": method, "params": params}
    if not notification:
        payload["id"] = request_id
    decoded = decode_rpc(json.dumps(payload).encode())
    assert isinstance(decoded, RpcRequest), decoded
    return decoded


def _envelope(reply: RpcReply) -> SnapshotEnvelope:
    assert reply.error is None
    result = reply.result
    assert isinstance(result, SnapshotEnvelope)
    return result
