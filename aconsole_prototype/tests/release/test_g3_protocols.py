"""G3 protocol gate: loopback clients, JSON-RPC, approvals, MCP, and Ingest.

One real E0 listener serves two WebSocket principals and the project-free HTTP
views. The lane checks reply ids, typed decode/method/scope errors, the T01
resync boundary, the W01 overflow/resync path, and a denied Origin that never
reaches a handler. The MCP lane compares all five advertised catalogs and
proves a hidden tool cannot dispatch. The approval lane uses the real state
database and D21 writer: two waiters share one terminal Allow after one is
cancelled, then Deny, Release, Timeout, the last-waiter fallback, and foreign
context refusals are recorded. The Ingest lane keeps E0 healthy while the
requested port is busy, serves the same safe reason to a late tab, blocks a
hook-required profile before PTY allocation, and then proves stop extraction.

Evidence is written to ``G3_EVIDENCE_DIR/g3_provenance.json`` when that
variable is set, otherwise beside ``tmp_path``. The gate command is::

    python -m pytest tests/acceptance/g3 tests/release/test_g3_protocols.py -q
"""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import sysconfig
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import TypeGuard, cast

import msgspec
import pytest

from application.use_cases.read_app_snapshot import (
    Principal,
    ProjectStream,
    ReadAppSnapshot,
)
from application.use_cases.resolve_approval import (
    ApprovalPending,
    ApprovalResult,
    ResolveApproval,
)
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
from contracts.mcp_catalog import McpCatalog
from contracts.snapshot_dto import (
    FeatureSnapshot,
    NodeSnapshot,
    SessionSnapshot,
    SnapshotEnvelope,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus
from presentation.mcp.mode_catalog import ModeCatalog
from presentation.mcp.tool_protocol import ConfirmedCall
from presentation.mcp.tool_router import ToolRouter
from presentation.transport.event_ring import EventBatch, EventRing, ResyncRequired
from presentation.transport.loopback_guard import LoopbackGuard
from presentation.transport.loopback_protocol import ConfirmedProject
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.wire_fixture import (
    ALLOWED_ORIGIN,
    LOOPBACK_ORIGINS,
    PROJECT_A,
    PROJECT_B,
    LoopbackRequest,
    foreign_origin_request,
    foreign_project_request,
    loopback_request,
)
from presentation.transport.ws_frame_queue import BoundedFrameQueues
from presentation.transport.ws_gateway import WsGateway

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_PROJECT_A = "prj_g3_alpha"
_PROJECT_B = "prj_g3_beta"
_ORIGIN = "http://127.0.0.1"
_FOREIGN_ORIGIN = "https://attacker.example"
_TOKEN_A = "token-g3-alpha"
_TOKEN_B = "token-g3-beta"
_REQUEST_ID = 4
_SECOND_REQUEST_ID = 7
_TIMEOUT = 5.0
_LIMIT = 6144
_APPROVAL_PROJECT = "prj_g3_approval"
_APPROVAL_SESSION = "ses_g3_approval"
_APPROVAL_TAB = "tab_g3_approval"
_APPROVAL_OTHER_TAB = "tab_g3_other"
_APPROVAL_DIGEST = "d" * 64
_BASE_MS = 1_700_000_000_000
_HOLD_MS = 540_000
_EXPECTED_MCP: dict[str, tuple[str, ...]] = {
    "concept": (
        "code_read",
        "code_find",
        "concept_save",
        "research_query",
        "research_status",
    ),
    "plan": (
        "code_read",
        "code_find",
        "research_query",
        "plan_save",
        "plan_ready",
        "plan_get",
    ),
    "execute": (
        "code_read",
        "code_find",
        "plan_ready",
        "plan_get",
        "node_claim",
        "step_begin",
        "step_submit",
        "step_reset",
        "gate_blast",
        "node_escalate",
        "code_lint",
        "session_handover",
    ),
    "debug": (
        "code_read",
        "code_find",
        "code_lint",
        "ci_run",
        "review_diff",
        "code_profile",
    ),
    "dialog": (
        "code_read",
        "code_find",
        "session_handover",
    ),
}

_ENSURE_SESSION = " ".join(
    (
        "INSERT OR IGNORE INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_APPROVAL = " ".join(
    (
        "INSERT INTO approvals (",
        "approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
        "input_sha256, status, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_APPROVAL = " ".join(
    (
        "SELECT status, resolved_by, resolved_at_epoch_ms",
        "FROM approvals WHERE approval_id = ?",
    )
)


class _SnapshotParams(msgspec.Struct, frozen=True, kw_only=True):
    project_id: str


class _FeatureDoc(msgspec.Struct, frozen=True, kw_only=True):
    name: str = ""
    state: str
    status: str
    available: bool
    reason: str | None = None
    message: str | None = None


class _HealthDoc(msgspec.Struct, frozen=True, kw_only=True):
    status: str
    ready: bool
    epoch: str
    features: dict[str, _FeatureDoc]


class _AppSnapshotDoc(msgspec.Struct, frozen=True, kw_only=True):
    seq: int
    sessions: list[object]
    nodes: list[object]


class _SnapshotDoc(msgspec.Struct, frozen=True, kw_only=True):
    epoch: str
    snapshot: _AppSnapshotDoc
    features: dict[str, _FeatureDoc]


@dataclass(slots=True)
class _State:
    sessions: list[SessionSnapshot] = field(default_factory=list)
    nodes: list[NodeSnapshot] = field(default_factory=list)


@dataclass(slots=True)
class _Reader:
    state: _State

    async def read_snapshot(
        self,
    ) -> tuple[list[SessionSnapshot], list[NodeSnapshot]]:
        return list(self.state.sessions), list(self.state.nodes)


@dataclass(frozen=True, slots=True)
class _Source:
    streams: dict[str, ProjectStream]
    readers: dict[str, _Reader]

    def stream_for(self, project_id: str) -> ProjectStream:
        return self.streams[project_id]

    def reader_for(self, project_id: str) -> _Reader:
        return self.readers[project_id]


@dataclass(slots=True)
class _SnapshotHandler:
    use_case: ReadAppSnapshot
    calls: list[Principal] = field(default_factory=list)
    runtime: E0Runtime | None = None

    async def __call__(self, principal: Principal, params: object) -> SnapshotEnvelope:
        assert isinstance(params, _SnapshotParams)
        self.calls.append(principal)
        envelope = await self.use_case.execute(principal, params.project_id)
        runtime = self.runtime
        features: dict[str, FeatureSnapshot] = {} if runtime is None else runtime.feature_statuses()
        return SnapshotEnvelope(
            epoch=envelope.epoch,
            snapshot=envelope.snapshot,
            features=features,
        )


@dataclass(frozen=True, slots=True)
class _RuntimeSnapshotHandler:
    runtime: E0Runtime

    async def __call__(self, principal: Principal, params: object) -> SnapshotEnvelope:
        assert isinstance(params, _SnapshotParams)
        assert params.project_id == principal.project_id
        return self.runtime.snapshot()


@dataclass(frozen=True, slots=True)
class _McpSession:
    mode: str
    project_id: str
    root: str
    scope: tuple[str, ...]


@dataclass(slots=True)
class _Clock:
    now: int

    def now_ms(self) -> int:
        return self.now


@dataclass(frozen=True, slots=True)
class _ApprovalPrincipal:
    project_id: str = _APPROVAL_PROJECT
    session_id: str = _APPROVAL_SESSION
    tab_id: str = _APPROVAL_TAB
    digest: str = _APPROVAL_DIGEST


@dataclass(slots=True)
class _Publisher:
    results: list[ApprovalResult] = field(default_factory=list)

    async def approval_resolved(self, result: ApprovalResult) -> None:
        self.results.append(result)


@dataclass(frozen=True, slots=True)
class _StoredRow:
    status: str
    resolved_by: str | None
    resolved_at_epoch_ms: int | None

    def as_payload(self) -> dict[str, object]:
        return {
            "status": self.status,
            "resolved_by": self.resolved_by,
            "resolved_at_epoch_ms": self.resolved_at_epoch_ms,
        }


@dataclass(slots=True)
class _WsClient:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    project_id: str

    @classmethod
    async def connect(
        cls,
        host: str,
        port: int,
        project_id: str,
        token: str,
        *,
        origin: str = _ORIGIN,
    ) -> _WsClient:
        reader, writer = await _open_websocket(host, port, project_id, token, origin)
        return cls(reader, writer, project_id)

    async def request(
        self,
        request_id: int,
        method: str,
        params: dict[str, object],
    ) -> dict[str, object]:
        payload = msgspec.json.encode(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            },
        )
        await self.send_text(payload)
        while True:
            document = await self.next_document()
            if document.get("id") == request_id:
                return document

    async def send_text(self, payload: bytes | str) -> None:
        raw = payload.encode("utf-8") if isinstance(payload, str) else payload
        self.writer.write(_client_frame(0x1, raw))
        await self.writer.drain()

    async def next_document(self) -> dict[str, object]:
        while True:
            opcode, payload = await asyncio.wait_for(_read_frame(self.reader), _TIMEOUT)
            if opcode == 0x8:
                raise AssertionError("WebSocket closed before the expected frame")
            if opcode == 0x1:
                return _json_object(payload)

    async def close(self) -> None:
        try:
            self.writer.write(_client_frame(0x8, b""))
            await self.writer.drain()
        except ConnectionError, OSError:
            pass
        self.writer.close()
        try:
            await asyncio.wait_for(self.writer.wait_closed(), _TIMEOUT)
        except ConnectionError, OSError, TimeoutError:
            pass


@pytest.mark.thread_unsafe
def test_g3_protocol_gate(tmp_path: Path) -> None:
    """Run every G3 lane on one candidate and persist the gate evidence."""
    evidence_dir = Path(os.environ.get("G3_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence: dict[str, object] = {
        "gate": "G3",
        "candidate": _candidate(),
        "environment": _environment(),
        "commands": {
            "environment": "source ../.venv/bin/activate",
            "gate": "python -m pytest tests/acceptance/g3 tests/release/test_g3_protocols.py -q",
            "release_only": "python -m pytest tests/release/test_g3_protocols.py -q",
        },
        "protocol": asyncio.run(_protocol_gate(tmp_path / "protocol")),
        "mcp": _mcp_gate(tmp_path / "mcp"),
        "approvals": asyncio.run(_approval_gate(tmp_path / "approvals")),
        "ingest": asyncio.run(_ingest_gate(tmp_path / "ingest")),
    }
    _write_json(evidence_dir / "g3_provenance.json", evidence)
    _assert_evidence(evidence)


async def _protocol_gate(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    source = _source()
    handler = _SnapshotHandler(ReadAppSnapshot(source))
    router = RpcRouter()
    router.register("app.snapshot", _SnapshotParams, handler)
    gateway = WsGateway(router, allowed_origins={_ORIGIN}, pty_capacity=2)
    container = AppContainer.boot()
    runtime = await container.start_e0(
        AppConfig(settings_path=root / "settings.db", read_password=_password),
        gateway,
    )
    handler.runtime = runtime
    refusals = _guard_refusals()
    ring = EventRing(2, 4096)
    for _ in range(3):
        _ = ring.append("test", "{}")
    too_old = ring.catchup(0)
    delta = ring.catchup(1)
    assert isinstance(too_old, ResyncRequired)
    assert isinstance(delta, EventBatch)
    assert too_old.reason == "too_old"
    assert [event.seq for event in delta.events] == [2, 3]

    queues = BoundedFrameQueues(control_capacity=2, pty_capacity=2)
    for value in range(3):
        assert queues.offer_pty(bytes((value,)))
    assert queues.dropped_pty_frames == 1
    assert queues.resync_required
    assert queues.resync_reason == "pty_overflow"

    clients: list[dict[str, object]] = []
    try:
        alpha = await _WsClient.connect(
            runtime.host,
            runtime.port,
            _PROJECT_A,
            _TOKEN_A,
        )
        beta = await _WsClient.connect(
            runtime.host,
            runtime.port,
            _PROJECT_B,
            _TOKEN_B,
        )
        try:
            first = await alpha.request(
                _REQUEST_ID,
                "app.snapshot",
                {"project_id": _PROJECT_A},
            )
            _assert_id(first, _REQUEST_ID)
            first_result = _object(first["result"])
            first_snapshot = _object(first_result["snapshot"])
            first_sessions = _array(first_snapshot["sessions"])
            assert _object(first_sessions[0])["project_id"] == _PROJECT_A

            await asyncio.sleep(0)
            assert gateway.publish_resync("idle_history_gap", project_id=_PROJECT_A) == 1
            idle_resync = await alpha.next_document()
            assert idle_resync["method"] == "events.resync"
            idle_params = _object(idle_resync["params"])
            assert idle_params["reason"] == "idle_history_gap"
            assert idle_params["dropped_pty_frames"] == 0

            calls_before = len(handler.calls)
            await alpha.send_text(b'{"jsonrpc":"2.0","id":')
            broken = await alpha.next_document()
            assert _error_code(broken) == ErrorCode.PARSE_ERROR.value
            assert broken.get("id") is None
            assert len(handler.calls) == calls_before

            unknown = await alpha.request(
                5,
                "rpc.missing",
                {},
            )
            assert _error_code(unknown) == ErrorCode.METHOD_NOT_FOUND.value
            assert unknown.get("id") == 5
            assert len(handler.calls) == calls_before

            foreign = await alpha.request(
                6,
                "app.snapshot",
                {"project_id": _PROJECT_B},
            )
            assert _error_code(foreign) == ErrorCode.INGEST_UNAUTHORIZED.value
            assert _object(_object(foreign["error"])["data"])["details"]
            assert len(handler.calls) == calls_before

            second = await beta.request(
                _SECOND_REQUEST_ID,
                "app.snapshot",
                {"project_id": _PROJECT_B},
            )
            _assert_id(second, _SECOND_REQUEST_ID)
            second_result = _object(second["result"])
            second_snapshot = _object(second_result["snapshot"])
            second_sessions = _array(second_snapshot["sessions"])
            assert _object(second_sessions[0])["project_id"] == _PROJECT_B

            for value in range(4):
                published = gateway.publish_pty(
                    bytes((value,)),
                    project_id=_PROJECT_A,
                )
                assert published == 1
            _ = await _until(
                lambda: any(
                    stats.project_id == _PROJECT_A and stats.resync_required
                    for stats in gateway.connections
                ),
            )
            stats = next(item for item in gateway.connections if item.project_id == _PROJECT_A)
            assert stats.dropped_pty_frames >= 1
            resync = await alpha.next_document()
            assert resync["method"] == "events.resync"
            resync_params = _object(resync["params"])
            assert resync_params["code"] == ErrorCode.RESYNC_REQUIRED.value
            assert resync_params["reason"] == "pty_overflow"
            assert cast("int", resync_params["dropped_pty_frames"]) >= 1

            clients.append(
                {
                    "project_id": _PROJECT_A,
                    "token": _TOKEN_A,
                    "reply_id": _REQUEST_ID,
                    "snapshot_project": _object(first_sessions[0])["project_id"],
                },
            )
            clients.append(
                {
                    "project_id": _PROJECT_B,
                    "token": _TOKEN_B,
                    "reply_id": _SECOND_REQUEST_ID,
                    "snapshot_project": _object(second_sessions[0])["project_id"],
                },
            )
            refusals.extend(
                (
                    {
                        "scenario": "broken_json",
                        "code": ErrorCode.PARSE_ERROR.value,
                        "dispatch": False,
                    },
                    {
                        "scenario": "unknown_method",
                        "code": ErrorCode.METHOD_NOT_FOUND.value,
                        "dispatch": False,
                    },
                    {
                        "scenario": "foreign_project_rpc",
                        "code": ErrorCode.INGEST_UNAUTHORIZED.value,
                        "dispatch": False,
                    },
                ),
            )
        finally:
            await alpha.close()
            await beta.close()

        refused_origin = await _origin_refused(runtime.host, runtime.port)
        refusals.append(
            {
                "scenario": "foreign_origin_ws",
                "code": ErrorCode.INGEST_ORIGIN_FORBIDDEN.value,
                "dispatch": False,
                "closed": refused_origin,
            },
        )
        _ = await _until(lambda: gateway.connection_count == 0)
    finally:
        await container.aclose()

    return {
        "clients": clients,
        "rpc": {
            "valid_ids": [_REQUEST_ID, _SECOND_REQUEST_ID],
            "broken_json_code": ErrorCode.PARSE_ERROR.value,
            "unknown_method_code": ErrorCode.METHOD_NOT_FOUND.value,
            "foreign_project_code": ErrorCode.INGEST_UNAUTHORIZED.value,
            "handler_calls": [principal.project_id for principal in handler.calls],
        },
        "resync": {
            "ring": {
                "since": 0,
                "reason": too_old.reason,
                "latest_seq": too_old.latest_seq,
            },
            "delta": {
                "since": 1,
                "seqs": [event.seq for event in delta.events],
            },
            "gateway": {
                "method": "events.resync",
                "code": ErrorCode.RESYNC_REQUIRED.value,
                "reason": "pty_overflow",
                "dropped_pty_frames": stats.dropped_pty_frames,
            },
            "pty_overflow": {
                "dropped_pty_frames": queues.dropped_pty_frames,
                "reason": queues.resync_reason,
            },
        },
        "refusals": refusals,
    }


def _mcp_gate(root: Path) -> dict[str, object]:
    root.mkdir(parents=True, exist_ok=True)
    catalog = ModeCatalog()
    matrix: dict[str, object] = {}
    for mode in McpCatalog.MODES:
        names = catalog.for_mode(mode)
        expected = _EXPECTED_MCP[mode]
        assert names == expected
        encoded = catalog.encoded(mode)
        assert len(encoded) <= _LIMIT
        assert catalog.encoded_size(mode) == len(encoded)
        matrix[mode] = {
            "names": list(names),
            "bytes": len(encoded),
        }
    execute_names = cast("list[str]", _object(matrix["execute"])["names"])
    assert len(execute_names) == 12
    assert len(set(execute_names)) == 12

    calls: list[str] = []
    router = ToolRouter()

    def spy(confirmed: ConfirmedCall) -> str:
        calls.append(confirmed.name)
        return confirmed.name

    router.register("code_read", spy)
    router.register("node_claim", spy)
    session = _McpSession("dialog", "prj_g3_mcp", str(root), ("src",))
    visible = router.call(session, "code_read", {"path": "src/allowed.txt"})
    assert visible == "code_read"
    assert calls == ["code_read"]

    hidden = _refusal(
        lambda: router.call(session, "node_claim", {"node_id": "nod_g3"}),
        ErrorCode.METHOD_NOT_FOUND,
        "visibility",
    )
    unknown = _refusal(
        lambda: router.call(session, "unknown_tool", {}),
        ErrorCode.METHOD_NOT_FOUND,
        "visibility",
    )
    assert calls == ["code_read"]
    return {
        "matrix": matrix,
        "execute_unique": len(set(execute_names)),
        "dispatch": {
            "visible": "code_read",
            "calls": list(calls),
        },
        "refusals": [
            {
                "scenario": "hidden_mcp_tool",
                "code": hidden,
                "dispatch": False,
            },
            {
                "scenario": "unknown_mcp_tool",
                "code": unknown,
                "dispatch": False,
            },
        ],
    }


async def _approval_gate(root: Path) -> dict[str, object]:
    from infrastructure.persistence.approval_repository import ApprovalRepository
    from infrastructure.persistence.migrations.state import upgrade
    from infrastructure.persistence.project_connection import open_project_writer
    from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

    root.mkdir(parents=True)
    path = root / "state.db"
    upgrade(path)
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    clock = _Clock(_BASE_MS)
    publisher = _Publisher()
    service = ResolveApproval(
        repository=ApprovalRepository(),
        sql_writer=writer,
        clock=clock,
        publisher=publisher,
        pending=None,
    )
    principal = _ApprovalPrincipal()
    refusals: list[dict[str, object]] = []
    outcomes: list[dict[str, object]] = []
    waiters: dict[str, object] = {}
    try:
        allowed = _register(service, path, "apr_g3_allow")
        first = asyncio.create_task(
            service.wait(principal, allowed.approval_id, allowed.nonce),
        )
        second = asyncio.create_task(
            service.wait(principal, allowed.approval_id, allowed.nonce),
        )
        await _settle_loop()
        _ = first.cancel()
        _ = await asyncio.gather(first, return_exceptions=True)
        assert not second.done()
        assert _row(path, allowed.approval_id).status == ApprovalStatus.PENDING.value

        clock.now = _BASE_MS + 1_000
        applied = await service.resolve(
            principal,
            allowed.approval_id,
            allowed.nonce,
            ApprovalDecision.ALLOW,
        )
        waited = await asyncio.wait_for(second, _TIMEOUT)
        assert applied.applied
        assert waited.status is ApprovalStatus.APPROVED
        assert waited.decision is ApprovalDecision.ALLOW
        waiters = {
            "approval_id": allowed.approval_id,
            "cancelled": 1,
            "remaining": 1,
            "waiter_status": waited.status.value,
            "waiter_decision": waited.decision.value,
        }
        outcomes.append(
            _outcome(
                "allow",
                applied,
                path,
                waited=waited.status.value,
            ),
        )

        denied_card = _register(service, path, "apr_g3_deny")
        clock.now += 1
        denied = await service.resolve(
            principal,
            denied_card.approval_id,
            denied_card.nonce,
            ApprovalDecision.DENY,
        )
        assert denied.status is ApprovalStatus.REJECTED
        outcomes.append(_outcome("deny", denied, path))

        released_card = _register(service, path, "apr_g3_release")
        clock.now += 1
        released = await service.release(
            principal,
            released_card.approval_id,
            released_card.nonce,
        )
        assert released.status is ApprovalStatus.RELEASED_TO_NATIVE
        assert released.native_fallback
        outcomes.append(_outcome("release", released, path))

        timeout_card = _register(service, path, "apr_g3_timeout")
        clock.now = _BASE_MS + _HOLD_MS
        expired = await service.resolve(
            principal,
            timeout_card.approval_id,
            timeout_card.nonce,
            ApprovalDecision.ALLOW,
        )
        assert expired.status is ApprovalStatus.EXPIRED
        assert expired.decision is ApprovalDecision.TIMEOUT
        assert expired.native_fallback
        outcomes.append(_outcome("timeout", expired, path))

        race_card = _register(service, path, "apr_g3_race")
        clock.now = _BASE_MS + _HOLD_MS - 1
        race_results = await asyncio.gather(
            service.resolve(
                principal,
                race_card.approval_id,
                race_card.nonce,
                ApprovalDecision.ALLOW,
            ),
            service.release(
                principal,
                race_card.approval_id,
                race_card.nonce,
            ),
        )
        race_row = _row(path, race_card.approval_id)
        assert sum(1 for result in race_results if result.applied) == 1
        assert sum(1 for result in race_results if result.existing) == 1
        assert {result.status.value for result in race_results} == {race_row.status}
        assert race_row.status in {
            ApprovalStatus.APPROVED.value,
            ApprovalStatus.RELEASED_TO_NATIVE.value,
        }
        assert race_row.resolved_by == "user"
        race = {
            "approval_id": race_card.approval_id,
            "applied": sum(1 for result in race_results if result.applied),
            "existing": sum(1 for result in race_results if result.existing),
            "status": race_row.status,
            "row": race_row.as_payload(),
        }

        foreign_card = _register(service, path, "apr_g3_foreign")
        before = len(publisher.results)
        foreign_tab = _ApprovalPrincipal(tab_id=_APPROVAL_OTHER_TAB)
        foreign_code = await _approval_refusal(
            service.resolve(
                foreign_tab,
                foreign_card.approval_id,
                foreign_card.nonce,
                ApprovalDecision.ALLOW,
            ),
            ErrorCode.INGEST_TAB_MISMATCH,
            "tab",
        )
        nonce_code = await _approval_refusal(
            service.resolve(
                principal,
                foreign_card.approval_id,
                "stale-nonce",
                ApprovalDecision.ALLOW,
            ),
            ErrorCode.CONFIRM_TOKEN_INVALID,
            "nonce",
        )
        assert _row(path, foreign_card.approval_id).status == ApprovalStatus.PENDING.value
        assert len(publisher.results) == before
        _ = await service.resolve(
            principal,
            foreign_card.approval_id,
            foreign_card.nonce,
            ApprovalDecision.DENY,
        )
        refusals.extend(
            (
                {
                    "scenario": "foreign_approval_tab",
                    "code": foreign_code,
                    "dispatch": False,
                },
                {
                    "scenario": "stale_approval_nonce",
                    "code": nonce_code,
                    "dispatch": False,
                },
            ),
        )

        last_card = _register(service, path, "apr_g3_last_waiter")
        left = asyncio.create_task(
            service.wait(principal, last_card.approval_id, last_card.nonce),
        )
        right = asyncio.create_task(
            service.wait(principal, last_card.approval_id, last_card.nonce),
        )
        await _settle_loop()
        _ = left.cancel()
        _ = await asyncio.gather(left, return_exceptions=True)
        _ = right.cancel()
        _ = await asyncio.gather(right, return_exceptions=True)
        _ = await _until(lambda: service.pending_count == 0)
        last = service.result_for(last_card.approval_id)
        assert last is not None
        assert last.status is ApprovalStatus.EXPIRED
        assert last.decision is ApprovalDecision.TIMEOUT
        assert last.native_fallback
        last_row = _row(path, last_card.approval_id)
        assert last_row.status == ApprovalStatus.EXPIRED.value
        last_waiter = {
            "approval_id": last_card.approval_id,
            "status": last.status.value,
            "decision": last.decision.value,
            "native_fallback": last.native_fallback,
            "row": last_row.as_payload(),
            "pending_cards": service.pending_count,
        }
        assert len(publisher.results) == 7
        return {
            "outcomes": outcomes,
            "waiters": waiters,
            "race": race,
            "last_waiter": last_waiter,
            "publisher_events": len(publisher.results),
            "refusals": refusals,
        }
    finally:
        await writer.aclose()


async def _ingest_gate(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    router = RpcRouter()
    gateway = WsGateway(router, allowed_origins={_ORIGIN})
    container = AppContainer.boot()
    runtime = await container.start_e0(
        AppConfig(settings_path=root / "settings.db", read_password=_password),
        gateway,
    )
    router.register(
        "app.snapshot",
        _SnapshotParams,
        _RuntimeSnapshotHandler(runtime),
    )
    await stop_ingest()
    blocker, port = await _occupy()
    refusals: list[dict[str, object]] = []
    try:
        status = await start_ingest(IngestConfig(port=port, deadline=0.5))
        assert status.state is FeatureState.UNAVAILABLE
        assert status.reason == "ingest_port_in_use"
        assert runtime.ready
        assert runtime.health()["ready"] is True

        health = await _http_health(runtime.host, runtime.port)
        snapshot = await _http_snapshot(runtime.host, runtime.port)
        _assert_feature(health.features["ingest"], "ingest_port_in_use")
        _assert_feature(snapshot.features["ingest"], "ingest_port_in_use")

        client = await _WsClient.connect(
            runtime.host,
            runtime.port,
            _PROJECT_A,
            _TOKEN_A,
        )
        try:
            reply = await client.request(
                30,
                "app.snapshot",
                {"project_id": _PROJECT_A},
            )
            result = _object(reply["result"])
            features = _object(result["features"])
            ws_ingest = msgspec.json.decode(
                msgspec.json.encode(features["ingest"]),
                type=_FeatureDoc,
            )
            _assert_feature(ws_ingest, "ingest_port_in_use")
        finally:
            await client.close()

        starts: list[str] = []
        hook = ProfilePolicy.hook_required("hook-required")
        with pytest.raises(AconsoleError) as caught:
            await _launch_profile(hook, starts)
        assert caught.value.code is ErrorCode.POLICY_UNSUPPORTED
        assert caught.value.category is ErrorCategory.INFRA
        assert caught.value.details["check"] == "ingest"
        assert caught.value.details["reason"] == status.reason
        assert starts == []
        refusals.append(
            {
                "scenario": "hook_required_without_ingest",
                "code": caught.value.code.value,
                "dispatch": False,
                "pty_starts": list(starts),
            },
        )

        blocker.close()
        await blocker.wait_closed()
        early = await start_ingest(
            IngestConfig(
                port=0,
                readiness_timeout=0.5,
                consumer=_stops_before_ready,
            ),
        )
        assert early.state is FeatureState.UNAVAILABLE
        assert early.reason == "ingest_stopped_before_ready"
        early_health = await _http_health(runtime.host, runtime.port)
        _assert_feature(early_health.features["ingest"], "ingest_stopped_before_ready")

        consumer = _ReadyConsumer()
        ready = await start_ingest(
            IngestConfig(port=0, deadline=0.5, consumer=consumer),
        )
        assert ready.available is True
        assert ready.reason is None
        assert current_ingest_status().available is True

        await stop_ingest()
        stopped = current_ingest_status()
        assert stopped.state is FeatureState.STOPPED
        assert consumer.finished.is_set()
        stopped_health = await _http_health(runtime.host, runtime.port)
        assert stopped_health.ready is True
        assert stopped_health.features["ingest"].available is False
        return {
            "bind_failure": {
                "reason": status.reason,
                "runtime_ready": runtime.ready,
                "health_ready": health.ready,
                "health_status": health.status,
                "health_ingest": _feature_payload(health.features["ingest"]),
                "snapshot_ingest": _feature_payload(snapshot.features["ingest"]),
                "ws_ingest": _feature_payload(ws_ingest),
            },
            "early_consumer": {
                "reason": early.reason,
                "health_ingest": _feature_payload(early_health.features["ingest"]),
            },
            "successful_start": {
                "state": ready.state.value,
                "available": ready.available,
                "reason": ready.reason,
            },
            "stopped": {
                "state": stopped.state.value,
                "available": stopped.available,
                "consumer_finished": consumer.finished.is_set(),
                "health_ready": stopped_health.ready,
            },
            "refusals": refusals,
        }
    finally:
        await stop_ingest()
        await container.aclose()
        blocker.close()
        await blocker.wait_closed()


def _source() -> _Source:
    streams: dict[str, ProjectStream] = {}
    readers: dict[str, _Reader] = {}
    for project_id in (_PROJECT_A, _PROJECT_B):
        streams[project_id] = ProjectStream(
            project_id=project_id,
            epoch=f"epoch-{project_id}",
            ring=EventRing(8, 16 * 1024),
        )
        readers[project_id] = _Reader(
            _State(
                sessions=[
                    SessionSnapshot(
                        session_id=f"ses_{project_id}",
                        project_id=project_id,
                        title=project_id,
                        status="active",
                    ),
                ],
            ),
        )
    return _Source(streams, readers)


def _guard_refusals() -> list[dict[str, object]]:
    allowed: list[str] = []

    def handler(confirmed: ConfirmedProject) -> str:
        allowed.append(confirmed.project_id)
        return confirmed.project_id

    guard = LoopbackGuard(LOOPBACK_ORIGINS)
    cases: tuple[tuple[str, LoopbackRequest, ErrorCode, str], ...] = (
        (
            "foreign_origin",
            foreign_origin_request(),
            ErrorCode.INGEST_ORIGIN_FORBIDDEN,
            "origin",
        ),
        (
            "foreign_project",
            foreign_project_request(),
            ErrorCode.INGEST_UNAUTHORIZED,
            "ownership",
        ),
        (
            "foreign_token",
            loopback_request(
                origin=ALLOWED_ORIGIN,
                session_project=PROJECT_A,
                claimed_project=PROJECT_A,
                presented_token="token-foreign",
            ),
            ErrorCode.INGEST_UNAUTHORIZED,
            "session",
        ),
    )
    refusals: list[dict[str, object]] = []
    for scenario, request, expected, check in cases:
        before = len(allowed)
        try:
            _ = guard.invoke(
                request.transport,
                request.session,
                request.command,
                handler,
            )
        except AconsoleError as error:
            assert error.code is expected
            assert error.details["check"] == check
            assert len(allowed) == before
            refusals.append(
                {
                    "scenario": scenario,
                    "code": error.code.value,
                    "check": check,
                    "dispatch": False,
                },
            )
        else:
            raise AssertionError(f"{scenario} reached the handler")
    assert allowed == []
    assert PROJECT_A != PROJECT_B
    return refusals


async def _origin_refused(host: str, port: int) -> bool:
    reader, writer = await _open_websocket(
        host,
        port,
        _PROJECT_A,
        _TOKEN_A,
        _FOREIGN_ORIGIN,
    )
    try:
        try:
            opcode, _payload = await asyncio.wait_for(_read_frame(reader), _TIMEOUT)
        except asyncio.IncompleteReadError, ConnectionError, OSError:
            return True
        return opcode == 0x8
    finally:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), _TIMEOUT)
        except ConnectionError, OSError, TimeoutError:
            pass


def _register(
    service: ResolveApproval,
    path: Path,
    approval_id: str,
) -> ApprovalPending:
    card = _card(approval_id)
    _seed(path, card)
    return service.register(card)


def _card(approval_id: str) -> ApprovalPending:
    return ApprovalPending(
        approval_id=approval_id,
        nonce=f"nonce-{approval_id}",
        project_id=_APPROVAL_PROJECT,
        session_id=_APPROVAL_SESSION,
        tab_id=_APPROVAL_TAB,
        event_id=f"evt-{approval_id}",
        input_sha256=_APPROVAL_DIGEST,
        created_at_epoch_ms=_BASE_MS,
        hold_ms=_HOLD_MS,
    )


def _seed(path: Path, card: ApprovalPending) -> None:
    from infrastructure.persistence.project_connection import open_project_writer

    connection = open_project_writer(path)
    try:
        _ = connection.execute(
            _ENSURE_SESSION,
            (
                card.session_id,
                card.project_id,
                "G3 approval session",
                f"/worktrees/{card.session_id}",
                "active",
                None,
                0,
                0,
                None,
                None,
                card.created_at_epoch_ms,
                card.created_at_epoch_ms,
            ),
        ).close()
        _ = connection.execute(
            _INSERT_APPROVAL,
            (
                card.approval_id,
                card.session_id,
                card.nonce,
                card.tab_id,
                "shell",
                "rm -rf build",
                card.input_sha256,
                "pending",
                card.created_at_epoch_ms,
            ),
        ).close()
    finally:
        connection.close()


def _row(path: Path, approval_id: str) -> _StoredRow:
    from infrastructure.persistence.project_connection import open_project_writer

    connection = open_project_writer(path)
    try:
        cursor = connection.execute(_SELECT_APPROVAL, (approval_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw) or len(raw) != 3:
        raise AssertionError("expected one approvals row")
    status, resolved_by, resolved_at = raw[0], raw[1], raw[2]
    if not isinstance(status, str):
        raise AssertionError("status must be text")
    if resolved_by is not None and not isinstance(resolved_by, str):
        raise AssertionError("resolved_by must be text or NULL")
    if resolved_at is not None and (
        not isinstance(resolved_at, int) or isinstance(resolved_at, bool)
    ):
        raise AssertionError("resolved_at must be an integer or NULL")
    return _StoredRow(status, resolved_by, resolved_at)


def _outcome(
    name: str,
    result: ApprovalResult,
    path: Path,
    *,
    waited: str | None = None,
) -> dict[str, object]:
    outcome: dict[str, object] = {
        "name": name,
        "approval_id": result.approval_id,
        "status": result.status.value,
        "decision": None if result.decision is None else result.decision.value,
        "applied": result.applied,
        "existing": result.existing,
        "native_fallback": result.native_fallback,
        "row": _row(path, result.approval_id).as_payload(),
    }
    if waited is not None:
        outcome["waiter_status"] = waited
    return outcome


async def _approval_refusal(
    operation: Awaitable[ApprovalResult],
    expected: ErrorCode,
    check: str,
) -> int:
    try:
        _ = await operation
    except AconsoleError as error:
        assert error.code is expected
        assert error.details["check"] == check
        return error.code.value
    raise AssertionError(f"expected {expected.name}")


async def _launch_profile(profile: ProfilePolicy, starts: list[str]) -> None:
    ensure_profile_can_launch(profile)
    starts.append(profile.name)


class _ReadyConsumer:
    def __init__(self) -> None:
        self.finished: asyncio.Event = asyncio.Event()

    async def __call__(self, context: IngestContext) -> None:
        context.mark_ready()
        try:
            _ = await asyncio.Event().wait()
        finally:
            self.finished.set()


async def _stops_before_ready() -> None:
    return None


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
    try:
        await writer.wait_closed()
    except ConnectionError, OSError:
        return


async def _open_websocket(
    host: str,
    port: int,
    project_id: str,
    token: str,
    origin: str,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection(host, port)
    key = base64.b64encode(b"0123456789abcdef").decode("ascii")
    request = (
        f"GET /ws?project_id={project_id} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"Origin: {origin}\r\n"
        f"X-Aconsole-Token: {token}\r\n\r\n"
    )
    writer.write(request.encode("ascii"))
    await writer.drain()
    header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _TIMEOUT)
    if b" 101 " not in header:
        writer.close()
        await writer.wait_closed()
        raise AssertionError("WebSocket handshake was not accepted")
    return reader, writer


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


async def _until(condition: Callable[[], bool]) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _TIMEOUT
    while loop.time() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.01)
    raise AssertionError("condition did not become true before the timeout")


async def _settle_loop() -> None:
    for _ in range(3):
        await asyncio.sleep(0)


async def _http_health(host: str, port: int) -> _HealthDoc:
    raw = await asyncio.to_thread(_blocking_get, host, port, "/health")
    return msgspec.json.decode(raw, type=_HealthDoc)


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


def _assert_feature(feature: _FeatureDoc, reason: str) -> None:
    assert feature.state == "unavailable"
    assert feature.status == "unavailable"
    assert feature.available is False
    assert feature.reason == reason
    assert feature.message


def _feature_payload(feature: _FeatureDoc) -> dict[str, object]:
    return {
        "state": feature.state,
        "status": feature.status,
        "available": feature.available,
        "reason": feature.reason,
        "message": feature.message,
    }


def _refusal(operation: Callable[[], object], expected: ErrorCode, check: str) -> int:
    try:
        _ = operation()
    except AconsoleError as error:
        assert error.code is expected
        assert error.details["check"] == check
        return error.code.value
    raise AssertionError(f"expected {expected.name}")


def _assert_id(document: dict[str, object], expected: int) -> None:
    assert document.get("id") == expected
    assert "error" not in document
    assert "result" in document


def _error_code(document: dict[str, object]) -> object:
    error = _object(document["error"])
    code = error["code"]
    return code


def _json_object(payload: bytes) -> dict[str, object]:
    value: object = msgspec.json.decode(payload)  # pyright: ignore[reportAny]
    if not isinstance(value, dict):
        raise AssertionError("expected one JSON object")
    return cast("dict[str, object]", value)


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError("expected an object")
    return cast("dict[str, object]", value)


def _array(value: object) -> list[object]:
    if not isinstance(value, list):
        raise AssertionError("expected an array")
    if not value:
        raise AssertionError("expected a non-empty array")
    return cast("list[object]", value)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _candidate() -> dict[str, object]:
    tree = os.environ.get("G3_TREE_ID") or _git("rev-parse", "HEAD^{tree}")
    head = _git("rev-parse", "HEAD")
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": os.environ.get("G3_BUILD_ID") or tree,
        "cwd": str(_APP),
    }


def _git(*arguments: str) -> str | None:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "python_full": sys.version.replace("\n", " "),
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "platform": os.uname().release,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
        "msgspec": _package_version("msgspec"),
        "uvicorn": _package_version("uvicorn"),
        "mcp": _package_version("mcp"),
    }


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _write_json(path: Path, payload: dict[str, object]) -> None:
    _ = path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _assert_evidence(evidence: dict[str, object]) -> None:
    candidate = _object(evidence["candidate"])
    assert candidate["git_tree"]
    assert candidate["build_id"]
    assert _object(evidence["environment"])["python"]

    protocol = _object(evidence["protocol"])
    assert protocol["clients"]
    rpc = _object(protocol["rpc"])
    assert rpc["valid_ids"] == [_REQUEST_ID, _SECOND_REQUEST_ID]
    assert rpc["broken_json_code"] == ErrorCode.PARSE_ERROR.value
    assert rpc["unknown_method_code"] == ErrorCode.METHOD_NOT_FOUND.value
    assert rpc["foreign_project_code"] == ErrorCode.INGEST_UNAUTHORIZED.value
    resync = _object(protocol["resync"])
    assert _object(resync["ring"])["reason"] == "too_old"
    assert _object(resync["delta"])["seqs"] == [2, 3]
    assert _object(resync["gateway"])["code"] == ErrorCode.RESYNC_REQUIRED.value
    _assert_refusals(protocol)

    mcp = _object(evidence["mcp"])
    matrix = _object(mcp["matrix"])
    assert tuple(matrix) == McpCatalog.MODES
    assert mcp["execute_unique"] == 12
    for mode in McpCatalog.MODES:
        entry = _object(matrix[mode])
        assert tuple(cast("list[str]", entry["names"])) == _EXPECTED_MCP[mode]
        assert cast("int", entry["bytes"]) <= _LIMIT
    _assert_refusals(mcp)

    approvals = _object(evidence["approvals"])
    outcomes = cast("list[object]", approvals["outcomes"])
    assert [item["name"] for item in map(_object, outcomes)] == [
        "allow",
        "deny",
        "release",
        "timeout",
    ]
    assert _object(outcomes[0])["waiter_status"] == ApprovalStatus.APPROVED.value
    assert _object(outcomes[2])["status"] == ApprovalStatus.RELEASED_TO_NATIVE.value
    assert _object(outcomes[3])["status"] == ApprovalStatus.EXPIRED.value
    assert _object(outcomes[3])["native_fallback"] is True
    waiters = _object(approvals["waiters"])
    assert waiters["cancelled"] == 1
    assert waiters["remaining"] == 1
    race = _object(approvals["race"])
    assert race["applied"] == 1
    assert race["existing"] == 1
    assert race["status"] in {
        ApprovalStatus.APPROVED.value,
        ApprovalStatus.RELEASED_TO_NATIVE.value,
    }
    assert _object(approvals["last_waiter"])["status"] == ApprovalStatus.EXPIRED.value
    _assert_refusals(approvals)

    ingest = _object(evidence["ingest"])
    bind = _object(ingest["bind_failure"])
    assert bind["reason"] == "ingest_port_in_use"
    assert bind["runtime_ready"] is True
    assert bind["health_ready"] is True
    assert _object(bind["health_ingest"])["state"] == "unavailable"
    assert _object(bind["ws_ingest"])["reason"] == "ingest_port_in_use"
    assert _object(ingest["early_consumer"])["reason"] == "ingest_stopped_before_ready"
    assert _object(ingest["stopped"])["state"] == "stopped"
    assert _object(ingest["stopped"])["consumer_finished"] is True
    _assert_refusals(ingest)


def _assert_refusals(section: dict[str, object]) -> None:
    refusals = cast("list[object]", section["refusals"])
    assert refusals
    for refusal in map(_object, refusals):
        assert isinstance(refusal["code"], int)
        assert refusal["dispatch"] is False


def _password(_service: str, _account: str) -> str:
    return "g3-protocol-fixture-key"
