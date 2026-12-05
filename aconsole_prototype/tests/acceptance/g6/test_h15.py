"""H15: complete a frozen plan only after all required obligations close.

The real state database, the published writer, the H01 freeze, and the H07
replacement are used throughout. A required L1 node is first held by a live
lease and then left blocked, so ``complete`` refuses both cases and writes no
audit. Replacing the blocked node with a fresh pending node still refuses until
the replacement is done. When every required L1 node is done, accepted,
cancelled, or superseded, the topology moves to ``COMPLETED`` and one durable
audit row is committed with it. A repeated command returns the same terminal
phase without a second receipt, and the plan remains readable after a restart.

A draft plan, a missing plan, a stale revision, a foreign project, and malformed
identifiers are refused before the stored topology changes.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.complete_plan import CompletePlan
from application.use_cases.draft_graph_dto import DraftNode
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.replace_node import ReplaceNode
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import (
    ActorRole,
    NodeStatus,
    TopologyPhase,
)
from domain.policies.gate_profile_spec import GateProfileSpec
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import (
    PlanRepository,
    load_plan,
    save_plan,
)
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h15"
_OTHER_PROJECT = "prj_h15_other"
_PLAN = "pln_h15"
_MISSING_PLAN = "pln_h15_missing"
_ROOT = "nod_h15_root"
_A = "nod_h15_a"
_B = "nod_h15_b"
_C = "nod_h15_c"
_TAB = "tab_h15"
_LEASE = "lease_h15"
_NOW_MS = 1_700_000_000_000

_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
).as_mapping()


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_live_lease_and_unfinished_nodes_block_until_replacement_is_done(
    tmp_path: Path,
) -> None:
    asyncio.run(_complete_after_replacement(tmp_path))


async def _complete_after_replacement(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    complete = CompletePlan(uow)
    replace = ReplaceNode(uow)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft()))
        frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), _edges())
        assert frozen.phase is TopologyPhase.FROZEN
        revision = frozen.topology.draft_revision
        assert _audit_count(path) == 0

        # 1. A live lease wins over every other completion predicate.
        await writer.submit(_claim_a)
        active = _read(path)
        assert active.nodes_by_key["A"].status is NodeStatus.IN_PROGRESS
        assert active.nodes_by_key["A"].lease_id == _LEASE
        with pytest.raises(AconsoleError) as lease:
            _ = await complete.complete(_human(), _PLAN, revision)
        assert lease.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert lease.value.details["check"] == "lease"
        assert lease.value.details["node_keys"] == ("A",)
        assert _read(path).topology.phase is TopologyPhase.FROZEN
        assert _audit_count(path) == 0

        # 2. With the lease gone, blocked B and pending C still block completion.
        await writer.submit(
            lambda connection: _set_nodes(
                connection,
                {"A": NodeStatus.DONE, "B": NodeStatus.BLOCKED},
                attempts={"B": 4},
            )
        )
        with pytest.raises(AconsoleError) as unfinished:
            _ = await complete.complete(_human(), _PLAN, revision)
        assert unfinished.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert unfinished.value.details["check"] == "status"
        assert unfinished.value.details["unfinished_node_keys"] == ("B", "C")
        assert _audit_count(path) == 0

        # 3. Replacing B with D moves both edges but D is still pending.
        receipt = await replace.replace(
            _human(),
            _B,
            DraftNode(
                key="D",
                level=1,
                paths=("src/d.py",),
                title="D",
                description="replacement for the blocked B",
            ),
        )
        assert receipt.old_status is NodeStatus.SUPERSEDED
        after_replace = _read(path)
        assert after_replace.nodes_by_key["B"].status is NodeStatus.SUPERSEDED
        assert after_replace.nodes_by_key["D"].status is NodeStatus.PENDING
        assert _edge_pairs(after_replace) == {
            (_ROOT, _A),
            (_A, receipt.new_node_id),
            (receipt.new_node_id, _C),
        }
        with pytest.raises(AconsoleError) as replacement_pending:
            _ = await complete.complete(_human(), _PLAN, revision)
        assert replacement_pending.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert replacement_pending.value.details["unfinished_node_keys"] == ("C", "D")
        assert _audit_count(path) == 0

        # 4. Every required L1 node is terminal; the pending L0 root is not an
        #    obligation. The terminal phase and its audit commit together.
        await writer.submit(
            lambda connection: _set_nodes(
                connection,
                {
                    "A": NodeStatus.DONE,
                    "C": NodeStatus.DONE,
                    "D": NodeStatus.DONE,
                },
            )
        )
        before = _read(path)
        phase = await complete.complete(_human(), _PLAN, revision)
        assert phase is TopologyPhase.COMPLETED
        completed = _read(path)
        assert completed.topology.phase is TopologyPhase.COMPLETED
        assert completed.nodes_by_key["ROOT"].status is NodeStatus.PENDING
        assert completed.nodes_by_key["B"].status is NodeStatus.SUPERSEDED
        assert completed.nodes_by_key["D"].status is NodeStatus.DONE
        assert completed.updated_at_epoch_ms > before.updated_at_epoch_ms
        assert _audit_count(path) == 1
        assert '"phase":"completed"' in _audit_outcome(path)

        # 5. A repeated command replays the audit and does not move the stamp.
        repeated = await complete.complete(_human(), _PLAN, revision)
        assert repeated is TopologyPhase.COMPLETED
        assert _read(path) == completed
        assert _audit_count(path) == 1
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.topology.phase is TopologyPhase.COMPLETED
    assert reopened.nodes_by_key["B"].status is NodeStatus.SUPERSEDED
    assert reopened.nodes_by_key["D"].status is NodeStatus.DONE
    assert reopened.nodes_by_key["ROOT"].status is NodeStatus.PENDING
    assert _audit_count(path) == 1


@pytest.mark.thread_unsafe
def test_accepted_and_cancelled_are_legal_and_refusals_leave_no_audit(
    tmp_path: Path,
) -> None:
    asyncio.run(_accepted_cancelled_and_refusals(tmp_path))


async def _accepted_cancelled_and_refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    complete = CompletePlan(uow)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft()))
        draft = _read(path)
        revision = draft.topology.draft_revision

        # A draft cannot complete, and malformed inputs never reach the writer.
        with pytest.raises(AconsoleError) as draft_refusal:
            _ = await complete.complete(_human(), _PLAN, revision)
        assert draft_refusal.value.code is ErrorCode.PLAN_FROZEN
        assert draft_refusal.value.details["check"] == "phase"

        for bad_plan in ("", "pln_h15\x00bad"):
            with pytest.raises(AconsoleError) as plan_id:
                _ = await complete.complete(_human(), bad_plan, revision)
            assert plan_id.value.code is ErrorCode.INVALID_PARAMS
            assert plan_id.value.details["check"] == "plan_id"
        for bad_revision in (-1, True, "0"):
            with pytest.raises(AconsoleError) as revision_refusal:
                _ = await complete.complete(
                    _human(),
                    _PLAN,
                    bad_revision,  # pyright: ignore[reportArgumentType]
                )
            assert revision_refusal.value.code is ErrorCode.INVALID_PARAMS
            assert revision_refusal.value.details["check"] == "expected_revision"
        with pytest.raises(AconsoleError) as foreign:
            _ = await complete.complete(
                _Principal(_OTHER_PROJECT),
                _PLAN,
                revision,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"
        with pytest.raises(AconsoleError) as missing:
            _ = await complete.complete(_human(), _MISSING_PLAN, revision)
        assert missing.value.code is ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "plan_scope"
        assert _read(path) == draft
        assert _audit_count(path) == 0

        frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), _edges())
        revision = frozen.topology.draft_revision

        # The expected revision is compared inside the writer before any write.
        with pytest.raises(AconsoleError) as stale:
            _ = await complete.complete(_human(), _PLAN, revision + 1)
        assert stale.value.code is ErrorCode.NODE_VERSION_CONFLICT
        assert stale.value.details["check"] == "draft_revision"
        assert stale.value.details["expected_revision"] == revision + 1
        assert stale.value.details["current_revision"] == revision
        assert _read(path).topology.phase is TopologyPhase.FROZEN
        assert _audit_count(path) == 0

        # Accepted and cancelled are legal terminal outcomes; C still blocks.
        await writer.submit(
            lambda connection: _set_nodes(
                connection,
                {"A": NodeStatus.ACCEPTED, "B": NodeStatus.CANCELLED},
            )
        )
        with pytest.raises(AconsoleError) as pending_c:
            _ = await complete.complete(_human(), _PLAN, revision)
        assert pending_c.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert pending_c.value.details["unfinished_node_keys"] == ("C",)
        assert pending_c.value.details["statuses"] == {"C": "pending"}
        assert _audit_count(path) == 0

        await writer.submit(lambda connection: _set_nodes(connection, {"C": NodeStatus.DONE}))
        phase = await complete.complete(_human(), _PLAN, revision)
        assert phase is TopologyPhase.COMPLETED
        completed = _read(path)
        assert completed.topology.phase is TopologyPhase.COMPLETED
        assert completed.nodes_by_key["A"].status is NodeStatus.ACCEPTED
        assert completed.nodes_by_key["B"].status is NodeStatus.CANCELLED
        assert _audit_count(path) == 1

        repeated = await complete.complete(_human(), _PLAN, revision)
        assert repeated is TopologyPhase.COMPLETED
        assert _read(path) == completed
        assert _audit_count(path) == 1
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.topology.phase is TopologyPhase.COMPLETED
    assert reopened.nodes_by_key["A"].status is NodeStatus.ACCEPTED
    assert reopened.nodes_by_key["B"].status is NodeStatus.CANCELLED
    assert _audit_count(path) == 1


def _claim_a(connection: sqlite3.Connection) -> None:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    node = plan.nodes_by_key["A"]
    _ = node.claim(_TAB, _LEASE, ttl_seconds=600.0)
    save_plan(connection, plan, _PROJECT)


def _set_nodes(
    connection: sqlite3.Connection,
    statuses: dict[str, NodeStatus],
    *,
    attempts: dict[str, int] | None = None,
) -> None:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    by_key = plan.nodes_by_key
    for key, status in statuses.items():
        node = by_key[key]
        node.status = status
        node.lease_id = None
        node.lease_tab_id = None
        node.lease_boot_id = None
        node.lease_expires_at = 0.0
        node.updated_at_epoch_ms = _NOW_MS
        if attempts is not None and key in attempts:
            node.attempts_used = attempts[key]
    save_plan(connection, plan, _PROJECT)


def _draft() -> PlanAggregate:
    nodes = (
        PlanNode(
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
        ),
        *(
            _leaf(node_id, key, f"src/{key.lower()}.py")
            for node_id, key in ((_A, "A"), (_B, "B"), (_C, "C"))
        ),
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H15 completion"),
        nodes=nodes,
        edges=_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _leaf(node_id: str, node_key: str, path: str) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=node_key,
        level=1,
        paths=(path,),
        title=node_key,
        parent_node_id=_ROOT,
        status=NodeStatus.PENDING,
        max_attempts=4,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return (
        FreezeContractItem(
            "ROOT",
            0,
            ("src",),
            invariants="public surface stays stable",
            gate_profile=_GATE,
            artifact_paths=("reports/h15-root.md",),
        ),
        *(FreezeContractItem(key, 1, (f"src/{key.lower()}.py",)) for key in ("A", "B", "C")),
    )


def _edges() -> tuple[PlanEdge, ...]:
    return (
        PlanEdge(_ROOT, _A, "blocks"),
        PlanEdge(_A, _B, "blocks"),
        PlanEdge(_B, _C, "blocks"),
    )


def _edge_pairs(plan: PlanAggregate) -> set[tuple[str, str]]:
    return {(edge.src_node_id, edge.dst_node_id) for edge in plan.edges}


def _read(path: Path) -> PlanAggregate:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
    assert plan is not None
    return plan


def _audit_count(path: Path) -> int:
    row = _one(
        path,
        "SELECT COUNT(*) FROM operation_replays WHERE operation = 'plan.complete'",
        (),
    )
    assert isinstance(row[0], int)
    return row[0]


def _audit_outcome(path: Path) -> str:
    row = _one(
        path,
        " ".join(
            (
                "SELECT outcome_json FROM operation_replays",
                "WHERE operation = 'plan.complete'",
            )
        ),
        (),
    )
    value = row[0]
    assert isinstance(value, str)
    return value


def _one(path: Path, query: str, parameters: tuple[object, ...]) -> tuple[object, ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(query, parameters)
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


def _open_state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _writer(path: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()
    return writer
