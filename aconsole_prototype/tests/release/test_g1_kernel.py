"""G1 kernel gate: E0, error JSON, five aggregates, and generated contracts.

The gate runs under a free-threaded interpreter started with ``PYTHON_GIL=0``.
E0 owns only the settings contour and one loopback listener. Project, agent,
and diagnostic echelons stay unloaded until their own activation cards run.
"""

from __future__ import annotations

import asyncio
import hashlib
import http.client
import sys
import sysconfig
import tracemalloc
from pathlib import Path
from typing import cast

import msgspec
import pytest

import gen_ts_contracts
from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer
from bootstrap.echelon import Echelon
from bootstrap.echelon_registry import EchelonRegistry
from contracts.snapshot_dto import SnapshotEnvelope
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.approval_record import ApprovalRecord
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.node_attempt import NodeAttempt
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import (
    ActorRole,
    ApprovalDecision,
    ApprovalStatus,
    AttemptStatus,
    L2StepCursor,
    NodeStatus,
    RiskTag,
    SessionStatus,
    TopologyPhase,
)
from presentation.transport.ws_gateway import WsGateway

_APP = Path(__file__).resolve().parents[2]
_UI_CONTRACTS = _APP / "src" / "presentation" / "client" / "src" / "contracts"
_PASSWORD = "g1-kernel-fixture-key"

_EXPECTED_CONTRACT_FILES = (
    "analysis_command.ts",
    "browser_command.ts",
    "catalog.ts",
    "cli_limits.ts",
    "command.ts",
    "concept.ts",
    "finding_fix.ts",
    "index.ts",
    "mcp.ts",
    "project_state.ts",
    "snapshot.ts",
    "stream.ts",
    "web.ts",
    "web_queue.ts",
)
_GATE_PROFILE: dict[str, tuple[str, ...]] = {
    "format": ("ruff", "format"),
    "fix": ("ruff", "check", "--fix"),
    "lint": ("ruff", "check"),
    "types": ("basedpyright",),
    "tests": ("pytest",),
}
_E1_E3_MODULE_PREFIXES = (
    "infrastructure.persistence.project_db_registry",
    "infrastructure.persistence.sqlite_writer_thread",
    "infrastructure.pty",
    "infrastructure.quality.diagnostic_fixtures",
    "presentation.transport.pty",
)


class _Health(msgspec.Struct):
    status: str
    ready: bool
    epoch: str
    echelons: dict[str, bool]
    factories: dict[str, int]


class _SnapshotBody(msgspec.Struct):
    seq: int
    sessions: list[object]
    nodes: list[object]


class _Snapshot(msgspec.Struct):
    epoch: str
    snapshot: _SnapshotBody


class _E0Observation(msgspec.Struct, frozen=True):
    endpoint: tuple[str, int]
    base_url: str
    loaded_modules: tuple[str, ...]
    opened_echelons: tuple[str, ...]
    factory_counts: dict[str, int]

    def as_payload(self) -> dict[str, JsonValue]:
        return {
            "endpoint": [self.endpoint[0], self.endpoint[1]],
            "base_url": self.base_url,
            "loaded_modules": list(self.loaded_modules),
            "opened_echelons": list(self.opened_echelons),
            "factory_counts": dict(self.factory_counts),
        }


def test_gil_is_disabled_for_the_kernel_gate() -> None:
    assert sysconfig.get_config_var("Py_GIL_DISABLED") == 1
    assert sys._is_gil_enabled() is False  # pyright: ignore[reportPrivateUsage]


@pytest.mark.thread_unsafe
def test_e0_starts_without_project_and_creates_no_e1_e3_resources(tmp_path: Path) -> None:
    observation = asyncio.run(_observe_e0(tmp_path))
    assert observation.endpoint[0] == "127.0.0.1"
    assert observation.endpoint[1] > 0
    assert observation.base_url.startswith("http://127.0.0.1:")
    assert observation.loaded_modules
    assert observation.opened_echelons == (Echelon.E0.value,)
    assert observation.factory_counts == {"e1": 0, "e2": 0, "e3": 0}
    assert JsonSerializer.dumps(observation.as_payload())


async def _observe_e0(tmp_path: Path) -> _E0Observation:
    container = AppContainer.boot()
    runtime = await container.start_e0(
        AppConfig(settings_path=tmp_path / "settings.db", read_password=_password),
        WsGateway(),
    )
    host, port = runtime.endpoint.host, runtime.endpoint.port
    try:
        assert runtime.ready
        assert runtime.opened_echelons == (Echelon.E0,)
        assert runtime.factory_counts == {"e1": 0, "e2": 0, "e3": 0}

        expected_modules = EchelonRegistry().load(Echelon.E0)
        assert expected_modules
        assert runtime.loaded_modules == expected_modules
        assert all(name in sys.modules for name in expected_modules)
        assert EchelonRegistry().load(Echelon.E1) == ()
        assert EchelonRegistry().load(Echelon.E2) == ()
        assert EchelonRegistry().load(Echelon.E3) == ()

        health = await asyncio.to_thread(_http_health, host, port)
        assert health.status == "ok"
        assert health.ready is True
        assert health.epoch == "e0"
        assert health.echelons == {"e0": True, "e1": False, "e2": False, "e3": False}
        assert health.factories == {"e1": 0, "e2": 0, "e3": 0}

        snapshot = await asyncio.to_thread(_http_snapshot, host, port)
        assert snapshot.epoch == "e0"
        assert snapshot.snapshot.seq == 0
        assert snapshot.snapshot.sessions == []
        assert snapshot.snapshot.nodes == []

        envelope = runtime.snapshot()
        assert isinstance(envelope, SnapshotEnvelope)
        assert envelope.snapshot.sessions == ()
        assert envelope.snapshot.nodes == ()

        assert not (tmp_path / "state.db").exists()
        assert not (tmp_path / "cache.db").exists()
        loaded = tuple(name for name in sys.modules if name.startswith(_E1_E3_MODULE_PREFIXES))
        assert loaded == ()
        assert not tracemalloc.is_tracing()

        return _E0Observation(
            endpoint=(host, port),
            base_url=runtime.base_url,
            loaded_modules=tuple(runtime.loaded_modules),
            opened_echelons=tuple(echelon.value for echelon in runtime.opened_echelons),
            factory_counts=dict(runtime.factory_counts),
        )
    finally:
        await container.aclose()
        assert not await _can_connect(host, port)


def test_error_types_survive_json_roundtrip() -> None:
    checked = 0
    for category in ErrorCategory:
        for code in ErrorCode:
            error = AconsoleError(
                code=code,
                category=category,
                message=f"{code.name}/{category.value}: юникод",
                retryable=checked % 2 == 1,
                hint=None if checked % 3 == 0 else f"hint-{checked}",
                details={
                    "check": "g1",
                    "code": code.value,
                    "nested": {
                        "category": category.value,
                        "values": [None, True, checked],
                    },
                },
            )
            assert _roundtrip_error(error) == error
            checked += 1
    assert checked == len(ErrorCode) * len(ErrorCategory)


def test_five_aggregates_keep_their_existing_transitions() -> None:
    _work_session_transitions()
    _plan_topology_transitions()
    _plan_node_transitions()
    _node_attempt_transitions()
    _approval_transitions()


def test_typescript_contract_generation_is_deterministic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    monkeypatch.setattr(gen_ts_contracts, "_OUT", first)
    gen_ts_contracts.main()
    monkeypatch.setattr(gen_ts_contracts, "_OUT", second)
    gen_ts_contracts.main()

    first_digest = _contracts_digest(first)
    second_digest = _contracts_digest(second)
    assert first_digest == second_digest
    assert sorted(path.name for path in first.glob("*.ts")) == list(_EXPECTED_CONTRACT_FILES)
    assert first_digest == _contracts_digest(_UI_CONTRACTS)


def _roundtrip_error(error: AconsoleError) -> AconsoleError:
    payload: dict[str, JsonValue] = {
        "code": error.code.value,
        "category": error.category.value,
        "message": error.message,
        "retryable": error.retryable,
        "hint": error.hint,
        "details": cast("dict[str, JsonValue]", dict(error.details)),
    }
    encoded = JsonSerializer.dumps(payload)
    decoded = JsonSerializer.loads(encoded)
    assert JsonSerializer.dumps(decoded) == encoded
    if not isinstance(decoded, dict):
        raise AssertionError("error envelope must decode to an object")
    document = cast("dict[str, JsonValue]", decoded)

    code = document["code"]
    category = document["category"]
    message = document["message"]
    retryable = document["retryable"]
    hint = document["hint"]
    details = document["details"]
    assert isinstance(code, int)
    assert isinstance(category, str)
    assert isinstance(message, str)
    assert isinstance(retryable, bool)
    assert hint is None or isinstance(hint, str)
    assert isinstance(details, dict)
    return AconsoleError(
        code=ErrorCode(code),
        category=ErrorCategory(category),
        message=message,
        retryable=retryable,
        hint=hint,
        details=cast("dict[str, object]", details),
    )


def _work_session_transitions() -> None:
    session = WorkSession("ses_g1", "prj_g1", "gate", "/work/g1")
    session.acquire_writer("tab_a")
    with pytest.raises(AconsoleError) as busy:
        session.acquire_writer("tab_b")
    assert busy.value.code == ErrorCode.WORKTREE_BUSY
    assert session.handoff_writer("tab_b") == "tab_a"
    session.release_writer("tab_b")
    assert session.writer_tab_id is None
    session.archive(workspace_removed=True)
    assert session.status == SessionStatus.ARCHIVED
    with pytest.raises(AconsoleError) as removed:
        session.restore()
    assert removed.value.code == ErrorCode.NODE_TRANSITION_INVALID


def _plan_topology_transitions() -> None:
    plan = PlanTopology("pln_g1", "gate")
    with pytest.raises(AconsoleError) as forbidden:
        plan.freeze(ActorRole.AGENT, _freeze_items(), (("a", "b"),))
    assert forbidden.value.code == ErrorCode.ROLE_FORBIDDEN

    plan.freeze(ActorRole.HUMAN, _freeze_items(), (("a", "b"),))
    assert plan.phase == TopologyPhase.FROZEN
    assert plan.baseline_nodes == 2
    assert plan.contract_sha256 is not None
    assert plan.gates_sha256 is not None
    with pytest.raises(AconsoleError) as growth:
        plan.register_manual_addition(ActorRole.HUMAN, 1)
    assert growth.value.code == ErrorCode.PLAN_FROZEN
    plan.complete()
    assert plan.phase == TopologyPhase.COMPLETED

    aborted = PlanTopology("pln_g1_abort", "gate")
    aborted.abort(ActorRole.HUMAN)
    assert aborted.phase == TopologyPhase.ABORTED


def _freeze_items() -> tuple[FreezeContractItem, ...]:
    return (
        FreezeContractItem("a", 0, ("src",), gate_profile=_GATE_PROFILE),
        FreezeContractItem("b", 1, ("src/b",), parent_paths=("src",)),
    )


def _plan_node_transitions() -> None:
    node = PlanNode("nod_g1", "pln_g1", "leaf", 1, ("src/leaf.py",))
    assert node.status == NodeStatus.PENDING
    assert node.claim("tab_a", "lease_g1", ttl_seconds=60) == 1
    assert node.status == NodeStatus.IN_PROGRESS
    node.handle_blast_verdict(False)
    assert node.status == NodeStatus.FAILED
    node.return_to_queue(ActorRole.HUMAN)
    assert node.status == NodeStatus.PENDING
    assert node.claim("tab_a", "lease_g1", ttl_seconds=60) == 2
    node.handle_blast_verdict(False)
    node.accept_commit(ActorRole.HUMAN, "abc123", "report://g1")
    assert node.status == NodeStatus.ACCEPTED
    with pytest.raises(AconsoleError) as terminal:
        node.cancel(ActorRole.HUMAN)
    assert terminal.value.code == ErrorCode.NODE_TRANSITION_INVALID

    review = PlanNode("nod_g1_review", "pln_g1", "leaf", 1, ("src/r.py",), review_required=True)
    _ = review.claim("tab_a", "lease_g1", ttl_seconds=60)
    review.handle_blast_verdict(True)
    assert review.status == NodeStatus.VERIFYING
    review.approve_verifying(ActorRole.HUMAN)
    assert review.status == NodeStatus.DONE

    blocked = PlanNode("nod_g1_blocked", "pln_g1", "leaf", 1, ("src/b.py",))
    blocked.attempts_used = blocked.max_attempts
    blocked.status = NodeStatus.FAILED
    with pytest.raises(AconsoleError) as exhausted:
        blocked.return_to_queue(ActorRole.HUMAN)
    assert exhausted.value.code == ErrorCode.ATTEMPTS_EXHAUSTED
    blocked.mark_superseded(ActorRole.HUMAN, "nod_g1_replacement")
    assert blocked.status == NodeStatus.SUPERSEDED

    cancelled = PlanNode("nod_g1_cancel", "pln_g1", "leaf", 1, ("src/c.py",))
    cancelled.cancel(ActorRole.HUMAN)
    assert cancelled.status == NodeStatus.CANCELLED


def _node_attempt_transitions() -> None:
    attempt = NodeAttempt("att_g1", "nod_g1", 1, "base-oid", "contract-sha")
    assert attempt.get_cursor() == L2StepCursor.SPEC
    for step in (L2StepCursor.SPEC, L2StepCursor.PATCH, L2StepCursor.TEST):
        _ = attempt.record_step(step, f"delta-{step.value}")
    with pytest.raises(AconsoleError) as early:
        attempt.mark_passed()
    assert early.value.code == ErrorCode.NODE_TRANSITION_INVALID
    _ = attempt.record_step(L2StepCursor.VERIFY, "delta-verify", receipt_hash="receipt")
    attempt.mark_passed()
    assert attempt.status == AttemptStatus.PASSED

    retry = NodeAttempt("att_g1_retry", "nod_g1", 2, "base-oid", "contract-sha")
    assert retry.get_cursor() == L2StepCursor.PATCH
    with pytest.raises(AconsoleError) as order:
        _ = retry.record_step(L2StepCursor.SPEC, "delta-spec")
    assert order.value.code == ErrorCode.NODE_TRANSITION_INVALID
    retry.mark_failed()
    retry.mark_abandoned()
    assert retry.status == AttemptStatus.ABANDONED

    with pytest.raises(AconsoleError) as bounded:
        _ = NodeAttempt("att_g1_over", "nod_g1", NodeAttempt.MAX_ATTEMPTS + 1, "base", "sha")
    assert bounded.value.code == ErrorCode.ATTEMPTS_EXHAUSTED


def _approval_transitions() -> None:
    assert (
        _approval().decide(
            ApprovalDecision.ALLOW,
            "nonce",
            remember_for_tab=True,
            now_epoch_s=1_100.0,
        )
        == ApprovalStatus.APPROVED
    )
    assert (
        _approval().decide(
            ApprovalDecision.DENY,
            "nonce",
            now_epoch_s=1_100.0,
        )
        == ApprovalStatus.REJECTED
    )
    assert (
        _approval().decide(
            ApprovalDecision.RELEASE_TO_NATIVE,
            "nonce",
            now_epoch_s=1_100.0,
        )
        == ApprovalStatus.RELEASED_TO_NATIVE
    )
    assert (
        _approval().decide(
            ApprovalDecision.TIMEOUT,
            "nonce",
            now_epoch_s=1_100.0,
        )
        == ApprovalStatus.EXPIRED
    )

    with pytest.raises(AconsoleError) as nonce:
        _ = _approval().decide(ApprovalDecision.ALLOW, "other", now_epoch_s=1_100.0)
    assert nonce.value.code == ErrorCode.CONFIRM_TOKEN_INVALID

    expired = _approval()
    with pytest.raises(AconsoleError) as late:
        _ = expired.decide(ApprovalDecision.DENY, "nonce", now_epoch_s=1_541.0)
    assert late.value.code == ErrorCode.APPROVAL_EXPIRED
    with pytest.raises(AconsoleError) as resolved:
        _ = expired.decide(ApprovalDecision.DENY, "nonce", now_epoch_s=1_100.0)
    assert resolved.value.code == ErrorCode.APPROVAL_NOT_FOUND


def _approval() -> ApprovalRecord:
    return ApprovalRecord(
        approval_id="apr_g1",
        nonce="nonce",
        tab_id="tab_g1",
        tool_name="shell",
        input_sha256="abc",
        risk_tags=(RiskTag.DESTRUCTIVE,),
        created_at_epoch_s=1_000.0,
    )


def _contracts_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.glob("*.ts")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


async def _can_connect(host: str, port: int) -> bool:
    try:
        _reader, writer = await asyncio.open_connection(host, port)
    except OSError:
        return False
    writer.close()
    await writer.wait_closed()
    return True


def _http_health(host: str, port: int) -> _Health:
    raw = _blocking_get(host, port, "/health")
    return msgspec.json.decode(raw, type=_Health)


def _http_snapshot(host: str, port: int) -> _Snapshot:
    raw = _blocking_get(host, port, "/snapshot")
    return msgspec.json.decode(raw, type=_Snapshot)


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


def _password(_service: str, _account: str) -> str:
    return _PASSWORD
