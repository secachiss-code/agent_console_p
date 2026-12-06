"""G6 orchestration gate: diamond freeze, claims, recovery, and growth.

One real state database and the published writer carry the whole gate. A
diamond draft is refused on its last node insert, retried under the same
request id, then frozen; a failing last edge insert is rolled back before the
successful freeze. The stored graph is checked against the Kahn layers and the
ready-node priority order.

Two tabs race for the same L1 claim, so exactly one fence commits. C is then
refused while B's overlapping live scope is held. A separate node keeps a
durable L2 request receipt and an old-boot lease across a writer restart; the
same request replays while the expired lease does not. Startup recovery
abandons only that old attempt.

Both manual recovery exits run on the diamond: B becomes superseded with its
incoming and outgoing edges moved to B2, while C is accepted with four failed
attempts and no successful gate receipt. A ten-node frozen baseline accepts two
manual additions and refuses the third.

Evidence is written to ``G6_EVIDENCE_DIR/g6_provenance.json`` when that
variable is set, otherwise under ``tmp_path``. The gate command is::

    python -m pytest tests/acceptance/g6 tests/release/test_g6_orchestration.py -q
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import sysconfig
import time
from dataclasses import dataclass, replace
from importlib import metadata
from pathlib import Path
from typing import TypeGuard, cast

import pytest

from application.use_cases.claim_node import ClaimNode, LeaseReceipt
from application.use_cases.draft_graph_dto import (
    DraftEdge,
    DraftGraph,
    DraftNode,
    DraftReceipt,
)
from application.use_cases.freeze_plan import FreezePlan, FrozenPlan
from application.use_cases.heartbeat_node import HeartbeatNode
from application.use_cases.list_ready_nodes import (
    list_ready,
    live_scopes,
    readiness_issue,
)
from application.use_cases.recover_attempts import RecoverAttempts
from application.use_cases.recover_node import RecoverNode
from application.use_cases.register_plan_addition import RegisterPlanAddition
from application.use_cases.replace_node import ReplaceNode
from application.use_cases.save_draft_plan import SaveDraftPlan
from application.use_cases.schedule_ready_node import (
    longest_remaining_paths,
    select_ready_node,
)
from application.use_cases.submit_node_step import SubmitNodeStep
from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import (
    ActorRole,
    AttemptStatus,
    L2StepCursor,
    NodeStatus,
    TopologyPhase,
)
from domain.graph.graph_algorithms import GraphAlgorithms
from domain.policies.gate_profile_spec import GateProfileSpec
from infrastructure.persistence.attempt_repository import StepReceipt
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_draft_uow import SqlitePlanDraftUnitOfWork
from infrastructure.persistence.plan_repository import load_plan, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_PROJECT = "prj_g6_gate"
_PLAN = "pln_g6_gate"
_GROWTH_PLAN = "pln_g6_growth"
_ROOT = "nod_g6_gate_root"
_GROWTH_ROOT = "nod_g6_growth_root"
_GROWTH_LEAVES = tuple(f"nod_g6_growth_leaf_{index}" for index in range(9))
_NOW_MS = 1_700_000_000_000
_EDITOR = "editor_g6_gate"
_TAB_A = "tab_g6_a"
_TAB_B1 = "tab_g6_b1"
_TAB_B2 = "tab_g6_b2"
_TAB_C = "tab_g6_c"
_TAB_E = "tab_g6_e"
_BOOT_OLD = "boot_g6_old"
_BOOT_NEW = "boot_g6_new"
_LEASE_A = "lease_g6_a"
_LEASE_B1 = "lease_g6_b1"
_LEASE_B2 = "lease_g6_b2"
_LEASE_C = "lease_g6_c"
_LEASE_E = "lease_g6_e"
_ATTEMPT_E = "att_g6_e_1"
_REQUEST_DRAFT = "req_g6_draft"
_REQUEST_STEP = "req_g6_step_spec"
_REQUEST_STEP_NEW = "req_g6_step_patch"
_B_ATTEMPTS = tuple(f"att_g6_b_{index}" for index in range(1, 5))
_C_ATTEMPTS = tuple(f"att_g6_c_{index}" for index in range(1, 5))
_ACCEPTED_OID = "a" * 40
_ACCEPTED_REPORT = "report://g6/gate/accepted-c"
_STEP_DELTA = "d" * 64
_NEW_STEP_DELTA = "e" * 64
_BASE_OID = "b" * 40

_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
).as_mapping()

_NODE_ROW = " ".join(
    (
        "SELECT status, fence, lease_id, lease_tab_id, lease_boot_id,",
        "attempts_used, version, accepted_commit_oid, accepted_report_ref,",
        "superseded_by_node_id",
        "FROM plan_nodes WHERE node_id = ?",
    )
)
_ATTEMPT_ROWS = " ".join(
    (
        "SELECT attempt_id, attempt_no, status, failure_reason",
        "FROM node_attempts WHERE node_id = ? ORDER BY attempt_no",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str
    boot_id: str | None = None
    actor: ActorRole = ActorRole.HUMAN


@dataclass(frozen=True, slots=True)
class _Editor:
    project_id: str
    actor_id: str


@dataclass(slots=True)
class _FakeClock:
    now: float

    def monotonic(self) -> float:
        return self.now


def _human(tab_id: str, boot_id: str | None = _BOOT_OLD) -> _Principal:
    return _Principal(_PROJECT, tab_id, boot_id, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_g6_orchestration_gate(tmp_path: Path) -> None:
    """Run every G6 lane on one candidate and persist the gate evidence."""
    evidence_dir = Path(os.environ.get("G6_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence: dict[str, object] = {
        "gate": "G6",
        "candidate": _candidate(),
        "environment": _environment(),
        "orchestration": asyncio.run(_gate(tmp_path / "gate")),
    }
    _write_json(evidence_dir / "g6_provenance.json", evidence)
    _assert_evidence(evidence)


async def _gate(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    path = _open_state(root)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        await writer.submit(lambda connection: save_plan(connection, _seed_plan()))
        save = SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, writer))
        draft_failure = await _draft_refusal(path, writer, save)
        draft_receipt = await _draft_retry(save)

        frozen, freeze_failure = await _freeze_diamond(path, writer, uow, draft_receipt)
        projection = _projection(frozen)
        claims = await _claims(path, writer, uow, draft_receipt)
        receipt_before, lease = await _request_receipt(writer, uow, frozen, draft_receipt)
        before_restart = _snapshot(path, _PLAN, draft_receipt.node_id("E"))
    finally:
        await writer.aclose()

    restarted = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, restarted)
    try:
        replay_save = SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, restarted))
        draft_after_restart = await _replay_draft(replay_save, draft_receipt)
        receipt_after, recovery, receipt_after_recovery = await _restart_receipt_lane(
            uow,
            lease,
            receipt_before,
        )
        superseded = await _supersede_b(path, writer=restarted, uow=uow, receipt=draft_receipt)
        accepted = await _accept_c(path, restarted, uow, draft_receipt)
        growth = await _growth_lane(path, restarted, uow)
        final = _read(path, _PLAN)
    finally:
        await restarted.aclose()

    return {
        "draft": {
            "failure": draft_failure,
            "receipt_before_restart": _draft_receipt_data(draft_receipt),
            "receipt_after_restart": _draft_receipt_data(draft_after_restart),
        },
        "freeze": {
            "failure": freeze_failure,
            "contract_sha256": frozen.contract_sha256,
            "gates_sha256": frozen.gates_sha256,
            "baseline_nodes": frozen.baseline_nodes,
        },
        "projection": projection,
        "claims": claims,
        "receipt": {
            "before_restart": _step_receipt_data(receipt_before),
            "after_restart": _step_receipt_data(receipt_after),
            "after_recovery": _step_receipt_data(receipt_after_recovery),
            "lease_before_restart": _lease_data(lease),
        },
        "restart": recovery,
        "edges": {
            "initial": before_restart["edges"],
            "final": _edge_id_pairs(final),
            "initial_keys": before_restart["edge_keys"],
            "final_keys": _edge_key_pairs(final),
        },
        "superseded": superseded,
        "accepted": accepted,
        "growth": growth,
        "before_restart": before_restart,
        "final_nodes": {key: _node_data(node) for key, node in sorted(final.nodes_by_key.items())},
    }


async def _draft_refusal(
    path: Path,
    writer: SqliteWriterThread,
    save: SaveDraftPlan,
) -> dict[str, object]:
    await writer.submit(_install_last_node_failure)
    with pytest.raises(sqlite3.IntegrityError, match="last node insert failed"):
        _ = await save.execute(
            _Editor(_PROJECT, _EDITOR),
            _PLAN,
            _REQUEST_DRAFT,
            1,
            _diamond_draft(),
        )
    rolled_back = _read(path, _PLAN)
    assert rolled_back.topology.draft_revision == 1
    assert tuple(sorted(rolled_back.nodes_by_key)) == ("ROOT",)
    assert rolled_back.edges == ()
    assert _replay_count(path) == 0
    await writer.submit(_drop_last_node_failure)
    return {
        "error": "last node insert failed",
        "revision": rolled_back.topology.draft_revision,
        "node_keys": sorted(rolled_back.nodes_by_key),
        "edge_count": len(rolled_back.edges),
        "replay_count": _replay_count(path),
    }


async def _draft_retry(save: SaveDraftPlan) -> DraftReceipt:
    receipt = await save.execute(
        _Editor(_PROJECT, _EDITOR),
        _PLAN,
        _REQUEST_DRAFT,
        1,
        _diamond_draft(),
    )
    assert receipt.revision == 2
    assert receipt.node_id("ROOT") == _ROOT
    assert tuple(sorted(receipt.node_id_by_key)) == ("A", "B", "C", "D", "E", "ROOT")
    assert len(receipt.edges) == 4
    return receipt


async def _freeze_diamond(
    path: Path,
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    receipt: DraftReceipt,
) -> tuple[FrozenPlan, dict[str, object]]:
    freeze = FreezePlan(uow)
    before = _read(path, _PLAN)
    await writer.submit(_install_last_edge_failure)
    with pytest.raises(sqlite3.IntegrityError, match="last edge failed"):
        _ = await freeze.execute(
            _human(_TAB_A),
            _PLAN,
            _items(),
            _plan_edges(receipt),
        )
    rolled_back = _read(path, _PLAN)
    assert rolled_back.topology.phase is TopologyPhase.DRAFT
    assert rolled_back.topology.draft_revision == 2
    assert len(rolled_back.nodes) == 6
    assert _edge_id_pairs(rolled_back) == _edge_id_pairs(before)
    failure: dict[str, object] = {
        "error": "last edge failed",
        "phase": rolled_back.topology.phase.value,
        "node_count": len(rolled_back.nodes),
        "edge_count": len(rolled_back.edges),
    }
    await writer.submit(_drop_last_edge_failure)

    frozen = await freeze.execute(
        _human(_TAB_A),
        _PLAN,
        _items(),
        _plan_edges(receipt),
    )
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.baseline_nodes == 6
    assert frozen.contract_sha256 is not None
    assert frozen.gates_sha256 is not None
    reread = _read(path, _PLAN)
    assert reread.topology.phase is TopologyPhase.FROZEN
    assert reread.topology.baseline_nodes == 6
    assert reread.topology.gross_added == 0
    assert {key: node.node_id for key, node in reread.nodes_by_key.items()} == (
        receipt.node_id_by_key
    )
    assert _edge_id_pairs(reread) == sorted(receipt.edges)
    return frozen, failure


def _projection(frozen: FrozenPlan) -> dict[str, object]:
    plan = _aggregate(frozen)
    l1_keys = tuple(sorted(node.node_key for node in plan.nodes if node.level == 1))
    layers = GraphAlgorithms.compute_layers_kahn(l1_keys, tuple(_edge_key_pairs(plan)))
    now = time.time()
    ready = list_ready(plan, now=now)
    selected = select_ready_node(plan, now=now)
    assert layers == [["A", "E"], ["B", "C"], ["D"]]
    assert tuple(node.node_key for node in ready) == ("A", "E")
    assert selected is not None
    assert selected.node_key == "A"
    return {
        "layers": layers,
        "ready": [node.node_key for node in ready],
        "selected": selected.node_key,
        "priorities": dict(sorted(longest_remaining_paths(plan).items())),
    }


async def _claims(
    path: Path,
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    receipt: DraftReceipt,
) -> dict[str, object]:
    ids = receipt.node_id_by_key
    claim = ClaimNode(uow)
    a = await claim.claim(_human(_TAB_A), ids["A"], 0, _LEASE_A)
    assert a.fence == 1
    assert a.status is NodeStatus.IN_PROGRESS
    await writer.submit(
        lambda connection: _set_node(
            connection,
            _PLAN,
            ids["A"],
            status=NodeStatus.DONE,
            clear_lease=True,
        )
    )

    plan_after_a = _read(path, _PLAN)
    ready_after_a = list_ready(plan_after_a, now=time.time())
    assert tuple(node.node_key for node in ready_after_a) == ("B", "C", "E")
    selected_after_a = select_ready_node(plan_after_a)
    assert selected_after_a is not None
    assert selected_after_a.node_key == "B"

    results = await asyncio.gather(
        claim.claim(_human(_TAB_B1), ids["B"], 0, _LEASE_B1),
        claim.claim(_human(_TAB_B2), ids["B"], 0, _LEASE_B2),
        return_exceptions=True,
    )
    winners = [item for item in results if _is_lease(item)]
    refusals = [item for item in results if isinstance(item, AconsoleError)]
    assert len(winners) == 1
    assert len(refusals) == 1
    assert refusals[0].code is ErrorCode.NODE_VERSION_CONFLICT
    winner = winners[0]
    assert winner.fence == 1
    assert winner.status is NodeStatus.IN_PROGRESS
    assert winner.tab_id in (_TAB_B1, _TAB_B2)

    plan = _read(path, _PLAN)
    c_row_before = _node_row_from_plan(plan, ids["C"])
    with pytest.raises(AconsoleError) as overlap:
        _ = await claim.claim(_human(_TAB_C), ids["C"], 0, _LEASE_C)
    assert overlap.value.code is ErrorCode.SCOPE_VIOLATION
    now = time.time()
    c_node = plan.by_id(ids["C"])
    assert c_node is not None
    issue = readiness_issue(plan, c_node, live_scopes(plan, now=now), now=now)
    assert issue is not None
    assert issue.check == "paths_overlap"
    assert issue.conflicting_scope is not None
    assert issue.conflicting_scope.node_key == "B"
    plan_after = _read(path, _PLAN)
    assert _node_row_from_plan(plan_after, ids["C"]) == c_row_before

    return {
        "A": _lease_data(a),
        "race": {
            "winner": _lease_data(winner),
            "loser_code": refusals[0].code.value,
            "loser_check": refusals[0].details.get("check"),
        },
        "scope": {
            "node": "C",
            "code": overlap.value.code.value,
            "check": issue.check,
            "conflicting_node_key": issue.conflicting_scope.node_key,
            "candidate_paths": list(c_node.paths),
            "active_paths": list(issue.conflicting_scope.paths),
            "overlap": True,
            "row_unchanged": True,
        },
    }


async def _request_receipt(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    frozen: FrozenPlan,
    receipt: DraftReceipt,
) -> tuple[StepReceipt, LeaseReceipt]:
    ids = receipt.node_id_by_key
    contract = frozen.contract_sha256
    assert contract is not None
    await writer.submit(
        lambda connection: _seed_attempt(
            connection,
            _ATTEMPT_E,
            ids["E"],
            1,
            contract,
            AttemptStatus.RUNNING,
        )
    )
    clock = _FakeClock(time.time())
    claimed = await ClaimNode(uow).claim(_human(_TAB_E), ids["E"], 0, _LEASE_E)
    assert claimed.fence == 1
    heartbeat = HeartbeatNode(uow, clock)
    clock.now = claimed.expires_at - 60.0
    renewed = await heartbeat.heartbeat(_human(_TAB_E), ids["E"], claimed.fence)
    assert renewed.fence == claimed.fence
    assert renewed.expires_at > claimed.expires_at

    submit = SubmitNodeStep(uow, clock)
    first = await submit.submit(
        _human(_TAB_E),
        _ATTEMPT_E,
        renewed.fence,
        _REQUEST_STEP,
        StepSubmission(L2StepCursor.SPEC, _STEP_DELTA),
    )
    assert first.seq == 1
    assert first.step is L2StepCursor.SPEC
    assert first.cursor is L2StepCursor.PATCH
    assert not first.replayed

    clock.now = renewed.expires_at + 1.0
    with pytest.raises(AconsoleError) as expired:
        _ = await submit.submit(
            _human(_TAB_E),
            _ATTEMPT_E,
            renewed.fence,
            _REQUEST_STEP_NEW,
            StepSubmission(L2StepCursor.PATCH, _NEW_STEP_DELTA),
        )
    assert expired.value.code is ErrorCode.LEASE_EXPIRED
    assert expired.value.details["check"] == "expiry"
    with pytest.raises(AconsoleError) as heartbeat_expired:
        _ = await heartbeat.heartbeat(_human(_TAB_E), ids["E"], renewed.fence)
    assert heartbeat_expired.value.code is ErrorCode.LEASE_EXPIRED

    found = await uow.find_step_by_request(_ATTEMPT_E, _REQUEST_STEP)
    assert found is not None
    assert found.seq == first.seq
    assert found.block_id == first.block_id
    return first, renewed


async def _replay_draft(
    save: SaveDraftPlan,
    receipt: DraftReceipt,
) -> DraftReceipt:
    replayed = await save.execute(
        _Editor(_PROJECT, _EDITOR),
        _PLAN,
        _REQUEST_DRAFT,
        1,
        _diamond_draft(),
    )
    assert replayed == receipt
    return replayed


async def _restart_receipt_lane(
    uow: SqlitePlanUnitOfWork,
    lease: LeaseReceipt,
    receipt: StepReceipt,
) -> tuple[StepReceipt, dict[str, object], StepReceipt]:
    clock = _FakeClock(lease.expires_at + 1.0)
    submit = SubmitNodeStep(uow, clock)
    replayed = await submit.submit(
        _human(_TAB_E),
        _ATTEMPT_E,
        lease.fence,
        _REQUEST_STEP,
        StepSubmission(L2StepCursor.SPEC, _STEP_DELTA),
    )
    assert replayed.replayed
    assert _same_step_receipt(replayed, receipt)

    with pytest.raises(AconsoleError) as heartbeat_expired:
        _ = await HeartbeatNode(uow, clock).heartbeat(_human(_TAB_E), lease.node_id, lease.fence)
    assert heartbeat_expired.value.code is ErrorCode.LEASE_EXPIRED

    recover = RecoverAttempts(uow)
    summary = await recover.recover(_PROJECT, _BOOT_NEW)
    assert summary.scanned == 1
    assert summary.abandoned == 1
    assert summary.attempt_ids == (_ATTEMPT_E,)
    second = await recover.recover(_PROJECT, _BOOT_NEW)
    assert second.scanned == 0
    assert second.abandoned == 0

    after_recovery = await submit.submit(
        _human(_TAB_E),
        _ATTEMPT_E,
        lease.fence,
        _REQUEST_STEP,
        StepSubmission(L2StepCursor.SPEC, _STEP_DELTA),
    )
    assert after_recovery.replayed
    assert _same_step_receipt(after_recovery, receipt)
    return (
        replayed,
        {
            "old_boot": _BOOT_OLD,
            "current_boot": _BOOT_NEW,
            "abandoned_attempts": list(summary.attempt_ids),
            "abandoned_nodes": list(summary.node_ids),
            "second_scan": second.scanned,
            "heartbeat_code": heartbeat_expired.value.code.value,
        },
        after_recovery,
    )


async def _supersede_b(
    path: Path,
    *,
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    receipt: DraftReceipt,
) -> dict[str, object]:
    ids = receipt.node_id_by_key
    await writer.submit(
        lambda connection: _set_node(
            connection,
            _PLAN,
            ids["B"],
            status=NodeStatus.BLOCKED,
            attempts_used=4,
            clear_lease=True,
        )
    )
    await writer.submit(lambda connection: _seed_attempts(connection, ids["B"], _B_ATTEMPTS))
    plan_before = _read(path, _PLAN)
    attempts_before = _attempt_rows(path, ids["B"])
    assert len(attempts_before) == 4
    assert _node_row_from_plan(plan_before, ids["B"])[0] == NodeStatus.BLOCKED.value

    replacement = await ReplaceNode(uow).replace(
        _human(_TAB_B1),
        ids["B"],
        DraftNode(
            key="B2",
            level=1,
            paths=("src/b2.py",),
            title="B2",
            parent_key="ROOT",
        ),
    )
    assert replacement.old_node_id == ids["B"]
    assert replacement.old_status is NodeStatus.SUPERSEDED
    assert replacement.new_status is NodeStatus.PENDING
    assert replacement.baseline_nodes == 6
    assert replacement.gross_added == 0
    assert replacement.old_attempts_used == 4
    assert replacement.old_fence == 2
    new_id = replacement.new_node_id
    plan_after = _read(path, _PLAN)
    old = plan_after.by_id(ids["B"])
    new = plan_after.by_id(new_id)
    assert old is not None
    assert new is not None
    assert old.status is NodeStatus.SUPERSEDED
    assert old.superseded_by_node_id == new_id
    assert old.attempts_used == 4
    assert new.node_key == "B2"
    assert new.status is NodeStatus.PENDING
    assert _edge_key_pairs(plan_after) == [
        ("A", "B2"),
        ("A", "C"),
        ("B2", "D"),
        ("C", "D"),
    ]
    assert _attempt_rows(path, ids["B"]) == attempts_before
    return {
        "old_node_id": ids["B"],
        "new_node_id": new_id,
        "old_status": old.status.value,
        "new_status": new.status.value,
        "old_fence": replacement.old_fence,
        "winning_fence": 1,
        "attempts": [_attempt_data(row) for row in attempts_before],
        "edges_before": _edge_key_pairs(plan_before),
        "edges_after": _edge_key_pairs(plan_after),
        "baseline_nodes": plan_after.topology.baseline_nodes,
        "gross_added": plan_after.topology.gross_added,
    }


async def _accept_c(
    path: Path,
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    receipt: DraftReceipt,
) -> dict[str, object]:
    ids = receipt.node_id_by_key
    await writer.submit(
        lambda connection: _set_node(
            connection,
            _PLAN,
            ids["C"],
            status=NodeStatus.BLOCKED,
            attempts_used=4,
            clear_lease=True,
        )
    )
    await writer.submit(lambda connection: _seed_attempts(connection, ids["C"], _C_ATTEMPTS))
    attempts_before = _attempt_rows(path, ids["C"])
    assert len(attempts_before) == 4

    accepted = await RecoverNode(uow).recover(
        _human(_TAB_C),
        ids["C"],
        _ACCEPTED_OID,
        _ACCEPTED_REPORT,
    )
    assert accepted.status is NodeStatus.ACCEPTED
    assert accepted.commit_oid == _ACCEPTED_OID
    assert accepted.report_ref == _ACCEPTED_REPORT
    assert accepted.attempts_used == 4
    assert accepted.created
    plan = _read(path, _PLAN)
    node = plan.by_id(ids["C"])
    assert node is not None
    assert node.status is NodeStatus.ACCEPTED
    assert _attempt_rows(path, ids["C"]) == attempts_before
    assert _gate_receipts(path) == 0
    assert _successful_receipts(path) == 0
    return {
        "node_id": ids["C"],
        "status": node.status.value,
        "commit_oid": node.accepted_commit_oid,
        "report_ref": node.accepted_report_ref,
        "attempts": [_attempt_data(row) for row in attempts_before],
        "gate_receipts": 0,
        "successful_receipts": 0,
    }


async def _growth_lane(
    path: Path,
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
) -> dict[str, object]:
    await writer.submit(lambda connection: save_plan(connection, _growth_draft()))
    freeze = FreezePlan(uow)
    await writer.submit(_install_growth_last_edge_failure)
    with pytest.raises(sqlite3.IntegrityError, match="growth edge failed"):
        _ = await freeze.execute(
            _human(_TAB_A),
            _GROWTH_PLAN,
            _growth_items(),
            _growth_edges(),
        )
    rolled_back = _read(path, _GROWTH_PLAN)
    assert rolled_back.topology.phase is TopologyPhase.DRAFT
    assert len(rolled_back.nodes) == 10
    assert len(rolled_back.edges) == 9
    await writer.submit(_drop_growth_last_edge_failure)

    frozen = await freeze.execute(
        _human(_TAB_A),
        _GROWTH_PLAN,
        _growth_items(),
        _growth_edges(),
    )
    assert frozen.baseline_nodes == 10
    add = RegisterPlanAddition(uow)
    first = await add.execute(_human(_TAB_A), _GROWTH_PLAN, 1)
    second = await add.execute(_human(_TAB_A), _GROWTH_PLAN, 1)
    assert (first.gross_added, second.gross_added) == (1, 2)
    assert first.max_gross_added == 2
    before = _read(path, _GROWTH_PLAN)
    snapshot = (
        before.topology,
        before.nodes,
        before.edges,
        before.updated_at_epoch_ms,
    )
    with pytest.raises(AconsoleError) as third:
        _ = await add.execute(_human(_TAB_A), _GROWTH_PLAN, 1)
    assert third.value.code is ErrorCode.PLAN_FROZEN
    assert "max 2" in third.value.message
    after = _read(path, _GROWTH_PLAN)
    assert after.topology == snapshot[0]
    assert after.nodes == snapshot[1]
    assert after.edges == snapshot[2]
    assert after.updated_at_epoch_ms == snapshot[3]
    assert after.topology.baseline_nodes == 10
    assert after.topology.gross_added == 2
    assert len(after.nodes) == 10
    assert len(after.edges) == 9
    return {
        "baseline_nodes": after.topology.baseline_nodes,
        "max_gross_added": first.max_gross_added,
        "gross_added": after.topology.gross_added,
        "third_code": third.value.code.value,
        "third_message": third.value.message,
        "node_count": len(after.nodes),
        "edge_count": len(after.edges),
        "rolled_back_phase": rolled_back.topology.phase.value,
    }


def _aggregate(frozen: FrozenPlan) -> PlanAggregate:
    return PlanAggregate(
        topology=frozen.topology,
        nodes=frozen.nodes,
        edges=frozen.edges,
        project_id=frozen.project_id,
        frozen_at_epoch_ms=frozen.frozen_at_epoch_ms,
    )


def _seed_plan() -> PlanAggregate:
    root = PlanNode(
        node_id=_ROOT,
        plan_id=_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Root",
        gate_profile=_GATE,
        status=NodeStatus.PENDING,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "G6 gate diamond", draft_revision=1),
        nodes=(root,),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _diamond_draft() -> DraftGraph:
    return DraftGraph(
        nodes=(
            DraftNode("ROOT", 0, ("src",), title="Root", gate_profile=_GATE),
            DraftNode("A", 1, ("src/a.py",), title="A", parent_key="ROOT"),
            DraftNode(
                "B",
                1,
                ("src/shared/impl.py",),
                title="B",
                parent_key="ROOT",
            ),
            DraftNode("C", 1, ("src/shared",), title="C", parent_key="ROOT"),
            DraftNode("D", 1, ("src/d.py",), title="D", parent_key="ROOT"),
            DraftNode("E", 1, ("src/e.py",), title="E", parent_key="ROOT"),
        ),
        edges=(
            DraftEdge("A", "B"),
            DraftEdge("A", "C"),
            DraftEdge("B", "D"),
            DraftEdge("C", "D"),
        ),
        title="G6 diamond",
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return (
        FreezeContractItem(
            "ROOT",
            0,
            ("src",),
            invariants="public surface stays stable",
            gate_profile=_GATE,
            artifact_paths=("reports/g6-root.md",),
        ),
        FreezeContractItem("A", 1, ("src/a.py",), parent_paths=("src",)),
        FreezeContractItem("B", 1, ("src/shared/impl.py",), parent_paths=("src",)),
        FreezeContractItem("C", 1, ("src/shared",), parent_paths=("src",)),
        FreezeContractItem("D", 1, ("src/d.py",), parent_paths=("src",)),
        FreezeContractItem("E", 1, ("src/e.py",), parent_paths=("src",)),
    )


def _plan_edges(receipt: DraftReceipt) -> tuple[PlanEdge, ...]:
    ids = receipt.node_id_by_key
    return (
        PlanEdge(ids["A"], ids["B"], "blocks"),
        PlanEdge(ids["A"], ids["C"], "blocks"),
        PlanEdge(ids["B"], ids["D"], "blocks"),
        PlanEdge(ids["C"], ids["D"], "blocks"),
    )


def _growth_draft() -> PlanAggregate:
    root = PlanNode(
        node_id=_GROWTH_ROOT,
        plan_id=_GROWTH_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Growth root",
        gate_profile=_GATE,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
    leaves = tuple(
        PlanNode(
            node_id=node_id,
            plan_id=_GROWTH_PLAN,
            node_key=f"LEAF_{index}",
            level=1,
            paths=(f"src/leaf_{index}.py",),
            title=f"Leaf {index}",
            parent_node_id=_GROWTH_ROOT,
            status=NodeStatus.PENDING,
            created_at_epoch_ms=_NOW_MS,
            updated_at_epoch_ms=_NOW_MS,
        )
        for index, node_id in enumerate(_GROWTH_LEAVES)
    )
    return PlanAggregate(
        topology=PlanTopology(_GROWTH_PLAN, "G6 growth baseline"),
        nodes=(root, *leaves),
        edges=_growth_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _growth_items() -> tuple[FreezeContractItem, ...]:
    root = FreezeContractItem(
        "ROOT",
        0,
        ("src",),
        invariants="growth baseline",
        gate_profile=_GATE,
        artifact_paths=("reports/g6-growth.md",),
    )
    leaves = tuple(
        FreezeContractItem(
            f"LEAF_{index}",
            1,
            (f"src/leaf_{index}.py",),
            parent_paths=("src",),
        )
        for index in range(9)
    )
    return (root, *leaves)


def _growth_edges() -> tuple[PlanEdge, ...]:
    return tuple(PlanEdge(_GROWTH_ROOT, node_id, "blocks") for node_id in _GROWTH_LEAVES)


def _set_node(
    connection: sqlite3.Connection,
    plan_id: str,
    node_id: str,
    *,
    status: NodeStatus | None = None,
    attempts_used: int | None = None,
    clear_lease: bool = False,
) -> None:
    plan = load_plan(connection, _PROJECT, plan_id)
    assert plan is not None
    nodes: list[PlanNode] = []
    found = False
    for node in plan.nodes:
        if node.node_id != node_id:
            nodes.append(node)
            continue
        found = True
        updated = node
        if status is not None:
            updated = replace(updated, status=status)
        if attempts_used is not None:
            updated = replace(updated, attempts_used=attempts_used)
        if clear_lease:
            updated = replace(
                updated,
                lease_id=None,
                lease_tab_id=None,
                lease_boot_id=None,
                lease_expires_at=0.0,
            )
        nodes.append(updated)
    assert found
    save_plan(connection, replace(plan, nodes=tuple(nodes)), _PROJECT)


def _seed_attempts(
    connection: sqlite3.Connection,
    node_id: str,
    attempt_ids: tuple[str, ...],
) -> None:
    for attempt_no, attempt_id in enumerate(attempt_ids, start=1):
        _seed_attempt(
            connection,
            attempt_id,
            node_id,
            attempt_no,
            "1" * 64,
            AttemptStatus.FAILED,
        )


def _seed_attempt(
    connection: sqlite3.Connection,
    attempt_id: str,
    node_id: str,
    attempt_no: int,
    contract: str,
    status: AttemptStatus,
) -> None:
    ended = _NOW_MS + attempt_no if status is not AttemptStatus.RUNNING else None
    connection.execute(
        " ".join(
            (
                "INSERT INTO node_attempts (",
                "attempt_id, node_id, attempt_no, base_oid,",
                "contract_sha256, status, failure_reason,",
                "started_at_epoch_ms, ended_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            attempt_id,
            node_id,
            attempt_no,
            _BASE_OID,
            contract,
            status.value,
            None if ended is None else "fixture_failure",
            _NOW_MS,
            ended,
        ),
    ).close()


def _install_last_node_failure(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        """
        CREATE TRIGGER fail_last_g6_node
        BEFORE INSERT ON plan_nodes
        WHEN (
            SELECT COUNT(*) FROM plan_nodes
            WHERE plan_id = 'pln_g6_gate'
        ) >= 5
        BEGIN
            SELECT RAISE(ABORT, 'last node insert failed');
        END
        """
    ).close()


def _drop_last_node_failure(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TRIGGER fail_last_g6_node").close()


def _install_last_edge_failure(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        """
        CREATE TRIGGER fail_last_g6_edge
        BEFORE INSERT ON plan_edges
        WHEN (SELECT COUNT(*) FROM plan_edges) >= 3
        BEGIN
            SELECT RAISE(ABORT, 'last edge failed');
        END
        """
    ).close()


def _drop_last_edge_failure(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TRIGGER fail_last_g6_edge").close()


def _install_growth_last_edge_failure(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        """
        CREATE TRIGGER fail_last_g6_growth_edge
        BEFORE INSERT ON plan_edges
        WHEN (
            SELECT COUNT(*)
            FROM plan_edges e
            JOIN plan_nodes n ON n.node_id = e.src_node_id
            WHERE n.plan_id = 'pln_g6_growth'
        ) >= 8
        BEGIN
            SELECT RAISE(ABORT, 'growth edge failed');
        END
        """
    ).close()


def _drop_growth_last_edge_failure(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TRIGGER fail_last_g6_growth_edge").close()


def _snapshot(path: Path, plan_id: str, e_node_id: str | None) -> dict[str, object]:
    plan = _read(path, plan_id)
    assert e_node_id is not None
    return {
        "nodes": {
            key: _node_data(node)
            for key, node in sorted(plan.nodes_by_key.items())
            if key in ("A", "B", "C", "E")
        },
        "edges": _edge_id_pairs(plan),
        "edge_keys": _edge_key_pairs(plan),
        "attempts": {
            "E": [_attempt_data(row) for row in _attempt_rows(path, e_node_id)],
        },
        "gate_receipts": _gate_receipts(path),
        "successful_receipts": _successful_receipts(path),
        "replay_count": _replay_count(path),
    }


def _node_data(node: PlanNode) -> dict[str, object]:
    return {
        "node_id": node.node_id,
        "node_key": node.node_key,
        "status": node.status.value,
        "fence": node.fence,
        "attempts_used": node.attempts_used,
        "version": node.version,
        "accepted_commit_oid": node.accepted_commit_oid,
        "accepted_report_ref": node.accepted_report_ref,
        "superseded_by_node_id": node.superseded_by_node_id,
    }


def _node_row_from_plan(plan: PlanAggregate, node_id: str) -> tuple[object, ...]:
    node = plan.by_id(node_id)
    assert node is not None
    return (
        node.status.value,
        node.fence,
        node.lease_id,
        node.lease_tab_id,
        node.lease_boot_id,
        node.attempts_used,
        node.version,
        node.accepted_commit_oid,
        node.accepted_report_ref,
        node.superseded_by_node_id,
    )


def _lease_data(receipt: LeaseReceipt) -> dict[str, object]:
    return {
        "node_id": receipt.node_id,
        "node_key": receipt.node_key,
        "lease_id": receipt.lease_id,
        "fence": receipt.fence,
        "tab_id": receipt.tab_id,
        "boot_id": receipt.boot_id,
        "attempts_used": receipt.attempts_used,
        "status": receipt.status.value,
        "version": receipt.version,
        "expires_at": receipt.expires_at,
    }


def _draft_receipt_data(receipt: DraftReceipt) -> dict[str, object]:
    return {
        "plan_id": receipt.plan_id,
        "request_id": receipt.request_id,
        "revision": receipt.revision,
        "node_ids": [list(item) for item in receipt.node_ids],
        "edges": [list(item) for item in receipt.edges],
    }


def _step_receipt_data(receipt: StepReceipt) -> dict[str, object]:
    cursor = receipt.cursor
    return {
        "attempt_id": receipt.attempt_id,
        "request_id": receipt.request_id,
        "seq": receipt.seq,
        "step": receipt.step.value,
        "block_id": receipt.block_id,
        "block_hash": receipt.block_hash,
        "receipt_hash": receipt.receipt_hash,
        "cursor": None if cursor is None else cursor.value,
        "replayed": receipt.replayed,
    }


def _same_step_receipt(left: StepReceipt, right: StepReceipt) -> bool:
    fields = ("attempt_id", "request_id", "seq", "step", "block_id", "block_hash", "cursor")
    return all(getattr(left, field) == getattr(right, field) for field in fields)


def _attempt_data(row: tuple[object, ...]) -> dict[str, object]:
    return {
        "attempt_id": row[0],
        "attempt_no": row[1],
        "status": row[2],
        "failure_reason": row[3],
    }


def _edge_id_pairs(plan: PlanAggregate) -> list[tuple[str, str]]:
    return [
        (edge.src_node_id, edge.dst_node_id)
        for edge in sorted(plan.edges, key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    ]


def _edge_key_pairs(plan: PlanAggregate) -> list[tuple[str, str]]:
    by_id = plan.nodes_by_id
    return sorted(
        (by_id[edge.src_node_id].node_key, by_id[edge.dst_node_id].node_key) for edge in plan.edges
    )


def _attempt_rows(path: Path, node_id: str) -> tuple[tuple[object, ...], ...]:
    return tuple(row for row in _all(path, _ATTEMPT_ROWS, (node_id,)) if _is_row(row))


def _gate_receipts(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM gate_receipts")


def _successful_receipts(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM gate_receipts WHERE passed = 1")


def _replay_count(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM operation_replays")


def _count(path: Path, sql: str) -> int:
    row = _one(path, sql, ())
    value = row[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _one(path: Path, sql: str, parameters: tuple[object, ...]) -> tuple[object, ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(sql, parameters)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw):
        raise AssertionError("expected one row")
    return raw


def _all(path: Path, sql: str, parameters: tuple[object, ...]) -> tuple[object, ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(sql, parameters)
        try:
            raw: list[object] = list(cursor.fetchall())
        finally:
            cursor.close()
    finally:
        connection.close()
    return tuple(raw)


def _read(path: Path, plan_id: str) -> PlanAggregate:
    connection = open_project_reader(path)
    try:
        plan = load_plan(connection, _PROJECT, plan_id)
    finally:
        connection.close()
    assert plan is not None
    return plan


def _open_state(root: Path) -> Path:
    project = root / "project"
    project.mkdir()
    path = project / "state.db"
    upgrade(path)
    return path


def _writer(path: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()
    return writer


def _is_lease(value: object) -> TypeGuard[LeaseReceipt]:
    return isinstance(value, LeaseReceipt)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _candidate() -> dict[str, object]:
    tree = os.environ.get("G6_TREE_ID") or _git("rev-parse", "HEAD^{tree}")
    head = _git("rev-parse", "HEAD")
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": os.environ.get("G6_BUILD_ID") or tree,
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
        "platform": os.uname().release,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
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


def _as_mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast("list[object]", value)


def _assert_evidence(evidence: dict[str, object]) -> None:
    orchestration = _as_mapping(evidence["orchestration"])
    edges = _as_mapping(orchestration["edges"])
    assert edges["initial_keys"] == [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")]
    assert edges["final_keys"] == [("A", "B2"), ("A", "C"), ("B2", "D"), ("C", "D")]
    superseded = _as_mapping(orchestration["superseded"])
    assert superseded["winning_fence"] == 1
    assert len(_as_list(superseded["attempts"])) == 4
    accepted = _as_mapping(orchestration["accepted"])
    assert accepted["status"] == NodeStatus.ACCEPTED.value
    assert len(_as_list(accepted["attempts"])) == 4
    assert accepted["successful_receipts"] == 0
    growth = _as_mapping(orchestration["growth"])
    assert growth["baseline_nodes"] == 10
    assert growth["gross_added"] == 2
    assert growth["third_code"] == ErrorCode.PLAN_FROZEN.value
    receipt = _as_mapping(orchestration["receipt"])
    before = _as_mapping(receipt["before_restart"])
    after = _as_mapping(receipt["after_restart"])
    assert before["replayed"] is False
    assert after["replayed"] is True
    assert before["block_id"] == after["block_id"]
    assert before["seq"] == after["seq"] == 1
