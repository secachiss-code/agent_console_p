"""T13: route the four PTY lifecycle commands through scoped bindings.

The test drives the real ``RpcRouter`` and JSON-RPC decoder with a terminal
directory owned by two sessions and two tabs. Every successful command reaches
exactly one service method with a parsed UUID and checked geometry. A foreign
session, project, or writer tab is refused before resize, stop, or subscribe,
and a repeated stop remains safe.
"""

from __future__ import annotations

import asyncio
import json
from uuid import UUID

import pytest

from application.use_cases.read_app_snapshot import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.pty_command_bindings import (
    PTY_COMMAND_METHODS,
    register_pty_commands,
)
from presentation.transport.pty_command_protocol import TerminalOwner
from presentation.transport.rpc_decoder import RpcRequest, decode_rpc
from presentation.transport.rpc_router import RpcReply, RpcRouter

_PROJECT = "prj_t13"
_OTHER_PROJECT = "prj_t13_other"
_SESSION_A = "ses_t13_a"
_SESSION_B = "ses_t13_b"
_TAB_A = "tab_t13_a"
_TAB_B = "tab_t13_b"
_PTY_A = UUID("00112233-4455-6677-8899-aabbccddeeff")
_PTY_B = UUID("ffeeddcc-bbaa-9988-7766-554433221100")
_INVALID_UUID = "not-a-uuid"
_NIL_UUID = "00000000-0000-0000-0000-000000000000"


class _Service:
    """A terminal directory that records every lifecycle operation."""

    def __init__(self) -> None:
        self.sessions: dict[str, TerminalOwner] = {
            _SESSION_A: TerminalOwner(_SESSION_A, _PROJECT, _TAB_A),
            _SESSION_B: TerminalOwner(_SESSION_B, _PROJECT, _TAB_B),
        }
        self.pty_owners: dict[UUID, TerminalOwner] = {
            _PTY_A: self.sessions[_SESSION_A],
            _PTY_B: self.sessions[_SESSION_B],
        }
        self.fds: dict[UUID, int] = {_PTY_A: 10, _PTY_B: 20}
        self.created: list[tuple[str, int, int]] = []
        self.resized: list[tuple[str, UUID, int, int]] = []
        self.subscribed: list[tuple[str, UUID]] = []
        self.stopped: list[tuple[str, UUID]] = []
        self.writes: list[bytes] = []

    def owner_of_session(self, session_id: str) -> TerminalOwner | None:
        return self.sessions.get(session_id)

    def owner_of(self, pty_id: UUID) -> TerminalOwner | None:
        return self.pty_owners.get(pty_id)

    async def create(self, session_id: str, cols: int, rows: int) -> object:
        self.created.append((session_id, cols, rows))
        return {"created": session_id, "cols": cols, "rows": rows}

    async def resize(self, session_id: str, pty_id: UUID, cols: int, rows: int) -> object:
        self.resized.append((session_id, pty_id, cols, rows))
        self.fds[pty_id] = 10 + cols + rows
        return {"pty_id": str(pty_id), "cols": cols, "rows": rows}

    def subscribe(self, session_id: str, pty_id: UUID) -> object:
        self.subscribed.append((session_id, pty_id))
        return {"pty_id": str(pty_id), "read_only": True}

    async def stop(self, session_id: str, pty_id: UUID) -> object:
        self.stopped.append((session_id, pty_id))
        if self.pty_owners.pop(pty_id, None) is None:
            return None
        return self.fds.pop(pty_id, None)


def _principal(tab_id: str = _TAB_A, project_id: str = _PROJECT) -> Principal:
    return Principal(project_id=project_id, tab_id=tab_id)


def _request(method: str, params: object) -> RpcRequest:
    payload = {"jsonrpc": "2.0", "id": 13, "method": method, "params": params}
    decoded = decode_rpc(json.dumps(payload).encode())
    assert isinstance(decoded, RpcRequest)
    return decoded


async def _route(
    router: RpcRouter,
    principal: Principal,
    method: str,
    params: object,
) -> RpcReply:
    reply = await router.route(principal, _request(method, params))
    assert isinstance(reply, RpcReply)
    return reply


async def _ok(
    router: RpcRouter,
    principal: Principal,
    method: str,
    params: object,
) -> object:
    reply = await _route(router, principal, method, params)
    assert reply.ok
    assert reply.error is None
    return reply.result


async def _refuse(
    router: RpcRouter,
    principal: Principal,
    method: str,
    params: object,
) -> AconsoleError:
    reply = await _route(router, principal, method, params)
    assert isinstance(reply.error, AconsoleError)
    return reply.error


def test_all_four_pty_methods_are_registered_and_dispatched() -> None:
    asyncio.run(_dispatch_all())


async def _dispatch_all() -> None:
    service = _Service()
    router = RpcRouter()

    register_pty_commands(router, service)

    assert router.methods == PTY_COMMAND_METHODS
    assert router.methods == ("pty.create", "pty.resize", "pty.subscribe", "pty.stop")

    tab_a = _principal()
    created = await _ok(
        router,
        tab_a,
        "pty.create",
        {"session_id": _SESSION_A, "cols": 120, "rows": 40},
    )
    resized = await _ok(
        router,
        tab_a,
        "pty.resize",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_A), "cols": 100, "rows": 30},
    )
    subscribed = await _ok(
        router,
        tab_a,
        "pty.subscribe",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_A)},
    )
    stopped = await _ok(
        router,
        tab_a,
        "pty.stop",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_A)},
    )

    assert created == {"created": _SESSION_A, "cols": 120, "rows": 40}
    assert resized == {"pty_id": str(_PTY_A), "cols": 100, "rows": 30}
    assert subscribed == {"pty_id": str(_PTY_A), "read_only": True}
    assert stopped == 140
    assert service.created == [(_SESSION_A, 120, 40)]
    assert service.resized == [(_SESSION_A, _PTY_A, 100, 30)]
    assert service.subscribed == [(_SESSION_A, _PTY_A)]
    assert service.stopped == [(_SESSION_A, _PTY_A)]
    assert service.writes == []


def test_foreign_pty_uuid_never_reaches_resize_subscribe_or_stop() -> None:
    asyncio.run(_foreign_uuid_is_refused())


async def _foreign_uuid_is_refused() -> None:
    service = _Service()
    router = _router(service)
    tab_a = _principal()
    fds = dict(service.fds)

    resize = await _refuse(
        router,
        tab_a,
        "pty.resize",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_B), "cols": 90, "rows": 25},
    )
    subscribe = await _refuse(
        router,
        tab_a,
        "pty.subscribe",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_B)},
    )
    stop = await _refuse(
        router,
        tab_a,
        "pty.stop",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_B)},
    )

    for error in (resize, subscribe, stop):
        assert error.code == ErrorCode.SCOPE_VIOLATION
        assert error.category == ErrorCategory.SECURITY
        assert error.details["check"] == "session"
        assert error.details["pty_id"] == str(_PTY_B)

    assert service.resized == []
    assert service.subscribed == []
    assert service.stopped == []
    assert service.writes == []
    assert service.fds == fds


def test_two_tabs_change_only_their_own_pty_and_repeat_stop_is_safe() -> None:
    asyncio.run(_two_tabs())


async def _two_tabs() -> None:
    service = _Service()
    router = _router(service)
    tab_a = _principal(_TAB_A)
    tab_b = _principal(_TAB_B)

    resized_a = await _ok(
        router,
        tab_a,
        "pty.resize",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_A), "cols": 81, "rows": 24},
    )
    own_fd = service.fds[_PTY_A]
    other_fd = service.fds[_PTY_B]

    busy = await _refuse(
        router,
        tab_a,
        "pty.resize",
        {"session_id": _SESSION_B, "pty_id": str(_PTY_B), "cols": 40, "rows": 10},
    )
    busy_create = await _refuse(
        router,
        tab_a,
        "pty.create",
        {"session_id": _SESSION_B},
    )
    busy_stop = await _refuse(
        router,
        tab_a,
        "pty.stop",
        {"session_id": _SESSION_B, "pty_id": str(_PTY_B)},
    )
    for error in (busy, busy_create, busy_stop):
        assert error.code == ErrorCode.WORKTREE_BUSY
        assert error.category == ErrorCategory.DOMAIN
        assert error.details["check"] == "writer"
        assert error.details["owner_tab_id"] == _TAB_B

    assert service.created == []
    assert service.stopped == []
    assert service.fds == {_PTY_A: own_fd, _PTY_B: other_fd}

    subscribed = await _ok(
        router,
        tab_b,
        "pty.subscribe",
        {"session_id": _SESSION_B, "pty_id": str(_PTY_B)},
    )
    assert subscribed == {"pty_id": str(_PTY_B), "read_only": True}
    assert service.writes == []

    first = await _ok(
        router,
        tab_a,
        "pty.stop",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_A)},
    )
    repeated = await _ok(
        router,
        tab_a,
        "pty.stop",
        {"session_id": _SESSION_A, "pty_id": str(_PTY_A)},
    )

    assert resized_a == {"pty_id": str(_PTY_A), "cols": 81, "rows": 24}
    assert first == own_fd
    assert repeated is None
    assert service.fds == {_PTY_B: other_fd}
    assert service.stopped == [(_SESSION_A, _PTY_A), (_SESSION_A, _PTY_A)]
    assert service.subscribed == [(_SESSION_B, _PTY_B)]


def test_invalid_uuid_and_geometry_stop_before_the_service() -> None:
    asyncio.run(_invalid_inputs())


async def _invalid_inputs() -> None:
    service = _Service()
    router = _router(service)
    tab_a = _principal()

    cases: tuple[tuple[str, dict[str, object], str], ...] = (
        (
            "pty.resize",
            {"session_id": _SESSION_A, "pty_id": _INVALID_UUID, "cols": 80, "rows": 24},
            "pty_id",
        ),
        (
            "pty.subscribe",
            {"session_id": _SESSION_A, "pty_id": _NIL_UUID},
            "pty_id",
        ),
        (
            "pty.stop",
            {"session_id": _SESSION_A, "pty_id": _INVALID_UUID},
            "pty_id",
        ),
        ("pty.create", {"session_id": _SESSION_A, "cols": 0, "rows": 24}, "geometry"),
        ("pty.create", {"session_id": _SESSION_A, "cols": 80, "rows": 65536}, "geometry"),
        (
            "pty.resize",
            {"session_id": _SESSION_A, "pty_id": str(_PTY_A), "cols": 80, "rows": -1},
            "geometry",
        ),
    )

    for method, payload, check in cases:
        error = await _refuse(router, tab_a, method, payload)
        assert error.code == ErrorCode.INVALID_PARAMS
        assert error.category == ErrorCategory.VALIDATION
        assert error.details["check"] == check

    assert service.created == []
    assert service.resized == []
    assert service.subscribed == []
    assert service.stopped == []
    assert service.writes == []


def test_foreign_project_is_refused_before_every_service_method() -> None:
    asyncio.run(_foreign_project())


async def _foreign_project() -> None:
    service = _Service()
    router = _router(service)
    foreign = _principal(_TAB_A, _OTHER_PROJECT)
    payloads = (
        ("pty.create", {"session_id": _SESSION_A}),
        (
            "pty.resize",
            {"session_id": _SESSION_A, "pty_id": str(_PTY_A), "cols": 80, "rows": 24},
        ),
        ("pty.subscribe", {"session_id": _SESSION_A, "pty_id": str(_PTY_A)}),
        ("pty.stop", {"session_id": _SESSION_A, "pty_id": str(_PTY_A)}),
    )

    for method, payload in payloads:
        error = await _refuse(router, foreign, method, payload)
        assert error.code == ErrorCode.INGEST_UNAUTHORIZED
        assert error.category == ErrorCategory.SECURITY
        assert error.details["check"] == "project"

    assert service.created == []
    assert service.resized == []
    assert service.subscribed == []
    assert service.stopped == []
    assert service.fds == {_PTY_A: 10, _PTY_B: 20}


def test_unknown_session_uuid_and_repeated_registration_are_atomic() -> None:
    asyncio.run(_unknown_and_repeat())


async def _unknown_and_repeat() -> None:
    service = _Service()
    router = RpcRouter()
    register_pty_commands(router, service)
    methods = router.methods

    with pytest.raises(ValueError, match="taken"):
        register_pty_commands(router, service)
    assert router.methods == methods

    tab_a = _principal()
    unknown_session = await _refuse(
        router,
        tab_a,
        "pty.create",
        {"session_id": "ses_t13_missing"},
    )
    unknown_pty = await _refuse(
        router,
        tab_a,
        "pty.resize",
        {
            "session_id": _SESSION_A,
            "pty_id": "11111111-2222-3333-4444-555555555555",
            "cols": 80,
            "rows": 24,
        },
    )

    assert unknown_session.code == ErrorCode.INVALID_PARAMS
    assert unknown_session.details["check"] == "session_id"
    assert unknown_pty.code == ErrorCode.INVALID_PARAMS
    assert unknown_pty.details["check"] == "pty_id"
    assert service.created == []
    assert service.resized == []


def _router(service: _Service) -> RpcRouter:
    router = RpcRouter()
    register_pty_commands(router, service)
    return router
