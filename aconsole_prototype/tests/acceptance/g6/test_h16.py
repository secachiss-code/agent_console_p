"""H16: abort a frozen plan by operator command.

A real state database, the published writer, and the H01 freeze are used. A
leaf is claimed and gets a running L2 attempt, so the plan has one live fence,
one lease, and one active attempt. An agent and a foreign project are rejected
before the writer is called and leave the stored row untouched. The operator
moves the plan to ``ABORTED`` in one commit, cancels the active node, advances
its fence, clears the lease, and abandons the running attempt. A late heartbeat
with the old fence and a late L2 submit are both refused. The post-commit audit
runs exactly once and observes the already committed phase.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.abort_plan import AbortedPlan, AbortPlan
from application.use_cases.freeze_plan import FreezePlan
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.entities.state_block import StateBlock
from domain.enums.domain_enums import (
    ActorRole,
    AttemptStatus,
    L2StepCursor,
    NodeStatus,
    TopologyPhase,
)
from domain.policies.gate_profile_spec import GateProfileSpec
from infrastructure.persistence.attempt_repository import AttemptRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import PlanRepository, load_plan, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, WriterEvent

_PROJECT = "prj_h16"
_OTHER_PROJECT = "prj_h16_other"
_PLAN = "pln_h16"
_MISSING_PLAN = "pln_h16_missing"
_ROOT = "nod_h16_root"
_LEAF = "nod_h16_leaf"
_ATTEMPT = "att_h16_leaf"
_TAB = "tab_h16"
_LEASE = "lease_h16"
_NOW_MS = 1_700_000_000_000

_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
).as_mapping()

_ATTEMPT_ROW = " ".join(
    (
        "SELECT status, ended_at_epoch_ms, failure_reason FROM node_attempts",
        "WHERE attempt_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor: ActorRole


@dataclass(slots=True)
class _Audit:
    path: Path
    events: list[AbortedPlan] = field(default_factory=list)
    observed_phases: list[TopologyPhase] = field(default_factory=list)

    async def plan_aborted(self, plan: AbortedPlan) -> None:
        self.events.append(plan)
        self.observed_phases.append(_read(self.path).topology.phase)


def _human() -> _Principal:
    return _Principal(_PROJECT, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_agent_is_rejected_and_operator_aborts_claims(tmp_path: Path) -> None:
    asyncio.run(_operator_abort(tmp_path))


async def _operator_abort(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    journal: list[WriterEvent] = []
    writer = _writer(path, journal)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    audit = _Audit(path)
    abort = AbortPlan(uow, audit)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft()))
        frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), _edges())
        assert frozen.phase is TopologyPhase.FROZEN

        old_fence, attempt_id = await writer.submit(_activate_leaf)
        before = _snapshot(path, attempt_id)
        assert _read(path).nodes_by_key["LEAF"].status is NodeStatus.IN_PROGRESS

        journal.clear()
        with pytest.raises(AconsoleError) as denied:
            _ = await abort.execute(_Principal(_PROJECT, ActorRole.AGENT), _PLAN)
        assert denied.value.code == ErrorCode.ROLE_FORBIDDEN
        assert journal == []
        assert audit.events == []
        assert _snapshot(path, attempt_id) == before

        journal.clear()
        with pytest.raises(AconsoleError) as foreign:
            _ = await abort.execute(_Principal(_OTHER_PROJECT, ActorRole.HUMAN), _PLAN)
        assert foreign.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert journal == []
        assert audit.events == []
        assert _snapshot(path, attempt_id) == before

        phase = await abort.execute(_human(), _PLAN)
        assert phase is TopologyPhase.ABORTED
        assert len(audit.events) == 1
        assert audit.observed_phases == [TopologyPhase.ABORTED]
        assert audit.events[0].plan_id == _PLAN
        assert audit.events[0].cancelled_node_ids == (_LEAF,)
        assert audit.events[0].abandoned_attempts == 1
        assert audit.events[0].audit_count == 1

        repeated = await abort.execute(_human(), _PLAN)
        assert repeated is TopologyPhase.ABORTED
        assert len(audit.events) == 1

        with pytest.raises(AconsoleError) as missing:
            _ = await abort.execute(_human(), _MISSING_PLAN)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        assert len(audit.events) == 1

        plan = _read(path)
        assert plan.topology.phase is TopologyPhase.ABORTED
        leaf = plan.nodes_by_key["LEAF"]
        root = plan.nodes_by_key["ROOT"]
        assert leaf.status is NodeStatus.CANCELLED
        assert leaf.fence == old_fence + 1
        assert leaf.lease_id is None
        assert leaf.lease_tab_id is None
        assert leaf.lease_boot_id is None
        assert leaf.lease_expires_at == 0.0
        assert root.status is NodeStatus.PENDING
        assert root.fence == 0
        assert root.lease_id is None
        assert _attempt_row(path, attempt_id)["status"] == AttemptStatus.ABANDONED.value

        with pytest.raises(AconsoleError) as stale:
            leaf.assert_active_lease(old_fence)
        assert stale.value.code in (
            ErrorCode.LEASE_EXPIRED,
            ErrorCode.LEASE_STALE_FENCE,
        )

        attempt = await AttemptRepository().read_async(writer, attempt_id)
        assert attempt is not None
        assert attempt.status is AttemptStatus.ABANDONED
        block = StateBlock(
            seq=1,
            step=L2StepCursor.SPEC,
            prev_block_hash=attempt.base_oid,
            contract_sha256=attempt.contract_sha256,
            delta_sha256="d" * 64,
        )
        with pytest.raises(AconsoleError) as rejected:
            _ = await AttemptRepository().append_async(
                writer,
                attempt_id,
                "req_h16",
                "digest_h16",
                block,
            )
        assert rejected.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert _count(path, "node_step_blocks", attempt_id) == 0
        assert len(audit.events) == 1
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.topology.phase is TopologyPhase.ABORTED
    assert reopened.nodes_by_key["LEAF"].status is NodeStatus.CANCELLED
    assert _attempt_row(path, _ATTEMPT)["status"] == AttemptStatus.ABANDONED.value


def _activate_leaf(connection: sqlite3.Connection) -> tuple[int, str]:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    leaf = plan.nodes_by_key["LEAF"]
    fence = leaf.claim(_TAB, _LEASE, ttl_seconds=600.0)
    save_plan(connection, plan, _PROJECT)
    contract = plan.topology.contract_sha256 or "0" * 64
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO node_attempts (attempt_id, node_id, attempt_no,",
                "base_oid, contract_sha256, status, started_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
            )
        ),
        (
            _ATTEMPT,
            _LEAF,
            leaf.attempts_used,
            "base_h16",
            contract,
            AttemptStatus.RUNNING.value,
            _NOW_MS,
        ),
    ).close()
    return fence, _ATTEMPT


def _snapshot(
    path: Path,
    attempt_id: str,
) -> tuple[PlanTopology, tuple[PlanNode, ...], tuple[PlanEdge, ...], int, dict[str, object]]:
    plan = _read(path)
    nodes = {node.node_key: node for node in plan.nodes}
    row = _attempt_row(path, attempt_id)
    return (
        plan.topology,
        plan.nodes,
        plan.edges,
        plan.updated_at_epoch_ms,
        {"LEAF": nodes["LEAF"], "attempt": row},
    )


def _attempt_row(path: Path, attempt_id: str) -> dict[str, object]:
    row = _one(path, _ATTEMPT_ROW, (attempt_id,))
    status, ended, reason = row
    return {"status": status, "ended_at_epoch_ms": ended, "failure_reason": reason}


def _count(path: Path, table: str, attempt_id: str) -> int:
    value = _one(
        path,
        f"SELECT COUNT(*) FROM {table} WHERE attempt_id = ?",
        (attempt_id,),
    )[0]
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


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _items() -> tuple[FreezeContractItem, FreezeContractItem]:
    return (
        FreezeContractItem(
            "ROOT",
            0,
            ("src",),
            invariants="public surface stays stable",
            gate_profile=_GATE,
            artifact_paths=("reports/h16-root.md",),
        ),
        FreezeContractItem(
            "LEAF",
            1,
            ("src/leaf.py",),
            parent_paths=("src",),
            artifact_paths=("reports/h16-leaf.md",),
        ),
    )


def _edges() -> tuple[PlanEdge, ...]:
    return (PlanEdge(_ROOT, _LEAF, "blocks"),)


def _draft() -> PlanAggregate:
    root = PlanNode(
        node_id=_ROOT,
        plan_id=_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Root",
        status=NodeStatus.PENDING,
    )
    leaf = PlanNode(
        node_id=_LEAF,
        plan_id=_PLAN,
        node_key="LEAF",
        level=1,
        paths=("src/leaf.py",),
        title="Leaf",
        parent_node_id=_ROOT,
        status=NodeStatus.PENDING,
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H16 abort"),
        nodes=(root, leaf),
        edges=_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _read(path: Path) -> PlanAggregate:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
    assert plan is not None
    return plan


def _open_state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _writer(path: Path, journal: list[WriterEvent]) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer, journal=journal)
    writer.start()
    return writer
