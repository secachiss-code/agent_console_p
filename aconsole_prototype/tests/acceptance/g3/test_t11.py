"""T11: register every base command with one DTO and one application handler.

The test sends the 22 wire snapshots through the real T02 decoder and T05
router. Every method must reach exactly one spy with the decoded DTO. A wrong
payload, a dead method, and a foreign project principal must stop before that
spy. Registration itself is all-or-nothing: missing, duplicate, and dead names
leave the router unchanged.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field

import msgspec
import pytest

from application.use_cases.read_app_snapshot import Principal as SnapshotPrincipal
from contracts.rpc_catalog import RpcCatalog
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_edge import PlanEdge
from presentation.transport.rpc_command_bindings import (
    ALL_COMMANDS,
    BASE_COMMANDS,
    COMMAND_METHODS,
    COMMAND_ROUTES,
    LIVE_COMMAND_METHODS,
    CommandBindingError,
    CommandBindings,
    register_commands,
    validate_live,
)
from presentation.transport.rpc_decoder import RpcDecodeError, RpcRequest, decode_rpc
from presentation.transport.rpc_router import RpcReply, RpcRouter

_PROJECT = "prj_t11"
_OTHER_PROJECT = "prj_t11_other"
_TAB = "tab_t11"
_SESSION = "ses_t11"
_NODE = "nod_t11"
_PLAN = "pln_t11"
_OID_A = "a" * 40
_OID_B = "b" * 40
_PTY_METHODS = (
    "pty.create", "pty.resize", "pty.subscribe", "pty.stop", "pty.status", "pty.runningLimits",
    "approval.pending", "approval.answer", "approval.config", "approval.saveSettings",
    "approval.addRule", "approval.deleteRule",
    "session.rename", "session.delete", "project.list", "project.forget",
    "project.close", "project.keepOpen", "project.touch",
    "analysis.status", "analysis.findings", "analysis.runs", "analysis.fileContext",
    "analysis.groups", "analysis.snippet",
    "analysis.run", "analysis.resetBaseline", "fix.start", "fix.queue",
    "fix.detail", "fix.apply", "fix.discard", "fix.preview", "fix.profiles", "fix.models",
    "fix.batch", "fix.events", "fix.control", "fix.settings", "extension.list",
    "extension.refresh",
    "extension.install", "extension.uninstall", "extension.configure",
    "web.list", "web.read", "web.ask", "web.open", "web.import", "web.keep", "web.verify",
    "web.delete",
    "web.configure",
    "web.claim",
    "web.delivery",
    "web.resolve",
    "web.options",
    "web.attach",
    "web.file",
    "web.saveSkill",
    "web.usage",
    "web.receive",
    "web.saveFile",
    "concept.read",
    "concept.save",
    "concept.restore",
    "concept.delete",
    "concept.configure",
    "concept.ask",
    "concept.decide",
    "usage.read",
    "usage.events",
    "usage.configure",
    "cache.settings.read",
    "cache.settings.configure",
    "cache.local.clear",
)

_SNAPSHOTS: tuple[tuple[str, dict[str, object]], ...] = (
    ("app.snapshot", {"project_id": _PROJECT}),
    ("events.catchup", {"since_seq": 7}),
    ("session.acquireWriter", {"session_id": _SESSION, "tab_id": _TAB}),
    ("session.handoff", {"session_id": _SESSION, "tab_id": "tab_t11_next"}),
    ("session.releaseWriter", {"session_id": _SESSION, "tab_id": _TAB}),
    ("session.archive", {"session_id": _SESSION, "workspace_removed": False}),
    ("session.restore", {"session_id": _SESSION}),
    (
        "session.integratePreview",
        {"session_id": _SESSION, "source_oid": _OID_A, "target_oid": _OID_B},
    ),
    (
        "session.integrate",
        {
            "session_id": _SESSION,
            "source_oid": _OID_A,
            "target_oid": _OID_B,
            "confirm_token": "tok_t11",
        },
    ),
    (
        "plan.freeze",
        {
            "plan_id": _PLAN,
            "items": [{"node_key": "root", "level": 0, "paths": ["src/root"]}],
            "edges": [],
        },
    ),
    ("plan.registerAddition", {"plan_id": _PLAN, "count": 1}),
    ("plan.complete", {"plan_id": _PLAN}),
    ("plan.abort", {"plan_id": _PLAN}),
    ("node.claim", {"node_id": _NODE, "tab_id": _TAB, "lease_id": "lease_t11"}),
    ("node.heartbeat", {"node_id": _NODE, "fence": 1}),
    ("node.returnToQueue", {"node_id": _NODE}),
    (
        "node.acceptCommit",
        {"node_id": _NODE, "commit_oid": _OID_A, "report_ref": "report://t11"},
    ),
    ("node.supersede", {"node_id": _NODE, "replacement_node_id": "nod_t11_new"}),
    ("node.cancel", {"node_id": _NODE}),
    ("node.approveVerifying", {"node_id": _NODE}),
    (
        "approval.decide",
        {"approval_id": "apr_t11", "decision": "allow", "nonce": "nonce_t11"},
    ),
    ("stream.subscribe", {"tab_id": _TAB}),
)
_ROUTE_BY_METHOD = {route.method: route for route in COMMAND_ROUTES}


@dataclass(frozen=True, slots=True)
class _Principal(SnapshotPrincipal):
    project_id: str = _PROJECT
    boot_id: str = "boot_t11"
    session_id: str = _SESSION


@dataclass(slots=True)
class _Spy:
    result: str

    calls: list[tuple[object, object]] = field(default_factory=list)

    async def __call__(self, principal: object, params: object) -> str:
        self.calls.append((principal, params))
        return self.result


class _FreezeUseCase:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[FreezeContractItem, ...], tuple[PlanEdge, ...]]] = []

    async def execute(
        self,
        principal: object,
        plan_id: str,
        items: tuple[FreezeContractItem, ...],
        edges: tuple[PlanEdge, ...],
    ) -> str:
        assert isinstance(principal, _Principal)
        self.calls.append((plan_id, items, edges))
        return "freeze-use-case"


class _SnapshotUseCase:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def execute(self, principal: object, project_id: str) -> str:
        assert isinstance(principal, _Principal)
        self.calls.append(project_id)
        return "snapshot-use-case"


def test_catalog_table_has_all_22_base_commands_once() -> None:
    assert len(COMMAND_ROUTES) == len(BASE_COMMANDS) == len(COMMAND_METHODS) == 22
    assert COMMAND_METHODS == RpcCatalog.LIVE[:22]
    assert tuple(method for method, _ in _SNAPSHOTS) == COMMAND_METHODS
    assert len(set(COMMAND_METHODS)) == len(COMMAND_METHODS)
    assert not set(COMMAND_METHODS) & set(RpcCatalog.DEAD)
    assert BASE_COMMANDS == COMMAND_ROUTES
    assert ALL_COMMANDS[: len(COMMAND_ROUTES)] == COMMAND_ROUTES
    assert "approval.release" in LIVE_COMMAND_METHODS


@pytest.mark.parametrize(("method", "payload"), _SNAPSHOTS, ids=[item[0] for item in _SNAPSHOTS])
def test_each_base_command_has_one_handler_and_decodes_its_dto(
    method: str,
    payload: dict[str, object],
) -> None:
    asyncio.run(_route_one(method, payload))


async def _route_one(method: str, payload: dict[str, object]) -> None:
    spies = _spies()
    router = _router(spies)
    principal = _Principal()
    request = _request(method, payload)

    reply = await router.route(principal, request)

    assert router.methods == COMMAND_METHODS
    assert isinstance(reply, RpcReply)
    assert reply.ok
    assert reply.error is None
    assert reply.result == f"result:{method}"
    route = _ROUTE_BY_METHOD[method]
    params_type = route.params_type
    assert params_type is not None
    decoded: object = msgspec.json.decode(  # pyright: ignore[reportUnknownVariableType]
        msgspec.json.encode(payload),
        type=params_type,
    )
    assert spies[method].calls == [(principal, decoded)]
    assert isinstance(spies[method].calls[0][1], params_type)
    assert all(not spy.calls for name, spy in spies.items() if name != method)


@pytest.mark.parametrize(("method", "_payload"), _SNAPSHOTS, ids=[item[0] for item in _SNAPSHOTS])
def test_a_wrong_payload_never_reaches_the_use_case(
    method: str,
    _payload: dict[str, object],
) -> None:
    asyncio.run(_wrong_payload(method))


async def _wrong_payload(method: str) -> None:
    spies = _spies()
    router = _router(spies)

    reply = await router.route(_Principal(), _request(method, {}))

    assert isinstance(reply, RpcReply)
    assert isinstance(reply.error, AconsoleError)
    assert reply.error.code == ErrorCode.INVALID_PARAMS
    assert reply.error.details["check"] == "params"
    assert all(not spy.calls for spy in spies.values())


def test_dead_rpc_names_are_rejected_by_the_decoder_and_never_dispatched() -> None:
    asyncio.run(_dead_names())


async def _dead_names() -> None:
    spies = _spies()
    router = _router(spies)
    frame = json.dumps(
        {"jsonrpc": "2.0", "id": 91, "method": "git/operation", "params": {}}
    ).encode()
    decoded = decode_rpc(frame)
    assert isinstance(decoded, RpcDecodeError)
    assert decoded.code == ErrorCode.METHOD_NOT_FOUND

    for index, dead in enumerate(RpcCatalog.DEAD):
        reply = await router.route(
            _Principal(),
            RpcRequest(index, False, dead, None),
        )
        assert isinstance(reply, RpcReply)
        assert isinstance(reply.error, AconsoleError)
        assert reply.error.code == ErrorCode.METHOD_NOT_FOUND
        assert reply.error.details["check"] == "method"

    assert not set(RpcCatalog.DEAD) & set(router.methods)
    assert all(not spy.calls for spy in spies.values())


def test_missing_duplicate_dead_and_repeated_registration_are_atomic() -> None:
    _missing_binding_is_rejected()
    _dead_binding_is_rejected()
    _repeated_registration_is_rejected()
    _already_registered_method_blocks_the_batch()


def _missing_binding_is_rejected() -> None:
    spies = _spies()
    del spies["stream.subscribe"]
    router = RpcRouter()

    with pytest.raises(CommandBindingError, match="stream.subscribe"):
        register_commands(router, CommandBindings(spies))

    assert router.methods == ()


def _dead_binding_is_rejected() -> None:
    spies = _spies()
    spies["git/operation"] = _Spy("dead")
    router = RpcRouter()

    with pytest.raises(CommandBindingError, match="dead RPC"):
        register_commands(router, CommandBindings(spies))

    assert router.methods == ()


def _repeated_registration_is_rejected() -> None:
    spies = _spies()
    bindings = CommandBindings(spies)
    router = _router(spies)

    with pytest.raises(CommandBindingError, match="already_registered"):
        register_commands(router, bindings)

    assert router.methods == COMMAND_METHODS


def _already_registered_method_blocks_the_batch() -> None:
    spies = _spies()
    router = RpcRouter()
    router.register("app.snapshot", None, _Spy("pre-existing"))

    with pytest.raises(CommandBindingError, match="already_registered"):
        register_commands(router, CommandBindings(spies))

    assert router.methods == ("app.snapshot",)


def test_foreign_principal_stops_before_the_use_case() -> None:
    asyncio.run(_foreign_principal())


async def _foreign_principal() -> None:
    spies = _spies()
    router = _router(spies, project_id=_PROJECT)
    foreign = _Principal(project_id=_OTHER_PROJECT)

    reply = await router.route(foreign, _request("node.cancel", {"node_id": _NODE}))

    assert isinstance(reply, RpcReply)
    assert isinstance(reply.error, AconsoleError)
    assert reply.error.code == ErrorCode.INGEST_UNAUTHORIZED
    assert reply.error.category == ErrorCategory.SECURITY
    assert reply.error.details["check"] == "project"
    assert spies["node.cancel"].calls == []

    owned = await router.route(_Principal(), _request("node.cancel", {"node_id": _NODE}))
    assert isinstance(owned, RpcReply)
    assert owned.ok
    assert len(spies["node.cancel"].calls) == 1


def test_two_argument_use_case_receives_the_project_field() -> None:
    asyncio.run(_snapshot_use_case())


async def _snapshot_use_case() -> None:
    use_case = _SnapshotUseCase()
    spies = _spies()
    bindings: dict[str, object] = dict(spies)
    bindings["app.snapshot"] = use_case
    router = _router(bindings)
    _, payload = _SNAPSHOTS[0]

    reply = await router.route(_Principal(), _request("app.snapshot", payload))

    assert isinstance(reply, RpcReply)
    assert reply.ok
    assert reply.result == "snapshot-use-case"
    assert use_case.calls == [_PROJECT]


def test_application_use_case_receives_typed_arguments() -> None:
    asyncio.run(_use_case_arguments())


async def _use_case_arguments() -> None:
    use_case = _FreezeUseCase()
    spies = _spies()
    bindings: dict[str, object] = dict(spies)
    bindings["plan.freeze"] = use_case
    router = _router(bindings)
    _, payload = _SNAPSHOTS[9]

    reply = await router.route(_Principal(), _request("plan.freeze", payload))

    assert isinstance(reply, RpcReply)
    assert reply.ok
    assert reply.result == "freeze-use-case"
    assert len(use_case.calls) == 1
    plan_id, items, edges = use_case.calls[0]
    assert plan_id == _PLAN
    assert items == (FreezeContractItem("root", 0, ("src/root",), None),)
    assert edges == ()


def test_release_and_full_live_validation_include_prior_pty_bindings() -> None:
    asyncio.run(_full_live())


async def _full_live() -> None:
    spies = _spies()
    release = _Spy("result:approval.release")
    extras = {
        method: _Spy(f"result:{method}")
        for method in (
            "session.create", "approval.removeRule", "feature.activate",
            "workspace.open", "profile.register",
        )
    }
    bindings = CommandBindings({**spies, **extras, "approval.release": release})
    router = RpcRouter()
    pty_spies = {name: _Spy(f"result:{name}") for name in _PTY_METHODS}
    router.register("workspace.readPanel", None, _Spy("result:workspace.readPanel"))
    for name, spy in pty_spies.items():
        router.register(name, None, spy)

    register_commands(router, bindings, expected=RpcCatalog.LIVE)
    validate_live(router)

    assert set(router.methods) == set(RpcCatalog.LIVE)
    assert "approval.release" in router.methods
    reply = await router.route(
        _Principal(),
        _request("approval.release", {"approval_id": "apr_t11", "nonce": "nonce_t11"}),
    )
    assert isinstance(reply, RpcReply)
    assert reply.ok
    assert reply.result == "result:approval.release"
    assert len(release.calls) == 1
    assert all(not spy.calls for spy in pty_spies.values())

    incomplete = RpcRouter()
    register_commands(incomplete, bindings)
    with pytest.raises(CommandBindingError, match="missing"):
        validate_live(incomplete)


def _spies() -> dict[str, _Spy]:
    return {method: _Spy(f"result:{method}") for method in COMMAND_METHODS}


def _router(spies: Mapping[str, object], *, project_id: str | None = None) -> RpcRouter:
    router = RpcRouter()
    register_commands(router, CommandBindings(spies, project_id=project_id))
    return router


def _request(method: str, params: object) -> RpcRequest:
    payload = {"jsonrpc": "2.0", "id": 11, "method": method, "params": params}
    decoded = decode_rpc(json.dumps(payload).encode())
    assert isinstance(decoded, RpcRequest)
    return decoded
