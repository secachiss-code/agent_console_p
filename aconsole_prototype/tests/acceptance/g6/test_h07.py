"""H07: replace one blocked node and move its edges atomically.

The real state database, the published writer, the H01 freeze, and the H10
growth counter are used throughout. A frozen ten-node plan has ``a -> b -> c``
with ``b`` blocked after four failed attempts and the +20% budget already spent.
Replacing ``b`` with ``d`` must produce ``a -> d -> c``, mark ``b`` superseded,
revoke its fence, keep its four attempts, and leave the baseline and the growth
counter unchanged. A self-loop edge that would become ``d -> d`` is refused with
``PLAN_CYCLE``. A trigger that fails the second edge insert rolls the new node,
the superseded status, the fence, and the old edges back together; the same
replacement succeeds once the trigger is removed.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.draft_graph_dto import DraftNode
from application.use_cases.freeze_plan import FreezePlan, FrozenPlan
from application.use_cases.register_plan_addition import RegisterPlanAddition
from application.use_cases.replace_node import ReplaceNode
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import load_plan, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h07"
_OTHER_PROJECT = "prj_h07_other"
_PLAN = "pln_h07"
_A = "nod_h07_a"
_B = "nod_h07_b"
_C = "nod_h07_c"
_MISSING = "nod_h07_missing"
_FILLERS = tuple(f"nod_h07_f{index}" for index in range(7))
_NOW_MS = 1_700_000_000_000
_BASE_OID = "a" * 40
_CONTRACT = "1" * 64
_ATTEMPTS = tuple(f"att_h07_b_{index}" for index in range(1, 5))

_OLD_ROW = " ".join(
    (
        "SELECT status, superseded_by_node_id, attempts_used, fence",
        "FROM plan_nodes WHERE node_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_replacement_moves_edges_and_preserves_history(tmp_path: Path) -> None:
    asyncio.run(_replace_lifecycle(tmp_path))


async def _replace_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    replace = ReplaceNode(uow)
    try:
        frozen = await _frozen_with_exhausted_cap(writer, uow)
        await writer.submit(lambda connection: _seed_attempts(connection))
        attempts_before = _attempt_rows(path)
        assert len(attempts_before) == 4
        assert _node_row(path, _B) == ("blocked", None, 4, 0)

        draft = _replacement_draft()
        with pytest.raises(AconsoleError) as agent:
            _ = await replace.replace(
                _Principal(_PROJECT, ActorRole.AGENT),
                _B,
                draft,
            )
        assert agent.value.code is ErrorCode.ROLE_FORBIDDEN
        assert agent.value.details["check"] == "actor"

        with pytest.raises(AconsoleError) as foreign:
            _ = await replace.replace(
                _Principal(_OTHER_PROJECT),
                _B,
                draft,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"

        with pytest.raises(AconsoleError) as missing:
            _ = await replace.replace(_human(), _MISSING, draft)
        assert missing.value.code is ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "node_scope"
        assert _node_row(path, _B) == ("blocked", None, 4, 0)

        receipt = await replace.replace(_human(), _B, draft)
        assert receipt.plan_id == _PLAN
        assert receipt.old_node_id == _B
        assert receipt.old_node_key == "B"
        assert receipt.new_node_key == "D"
        assert receipt.new_node_id.startswith("nod_")
        assert receipt.old_status is NodeStatus.SUPERSEDED
        assert receipt.new_status is NodeStatus.PENDING
        assert receipt.baseline_nodes == 10
        assert receipt.gross_added == 2
        assert receipt.old_attempts_used == 4
        assert receipt.new_attempts_used == 0
        assert receipt.old_fence == 1

        plan = _read(path)
        old = _node(plan, _B)
        new = _node(plan, receipt.new_node_id)
        assert old.node_key == "B"
        assert old.status is NodeStatus.SUPERSEDED
        assert old.superseded_by_node_id == receipt.new_node_id
        assert old.attempts_used == 4
        assert old.fence == 1
        assert new.node_key == "D"
        assert new.status is NodeStatus.PENDING
        assert new.attempts_used == 0
        assert new.max_attempts == 4
        assert new.fence == 0
        assert new.paths == ("src/d.py",)
        assert new.title == "D"
        assert plan.topology.phase is TopologyPhase.FROZEN
        assert plan.topology.baseline_nodes == 10
        assert plan.topology.gross_added == 2
        assert plan.topology.contract_sha256 == frozen.contract_sha256
        assert plan.topology.gates_sha256 == frozen.gates_sha256
        assert _edge_pairs(plan) == {
            (_A, receipt.new_node_id),
            (receipt.new_node_id, _C),
        }
        assert all(_B not in edge for edge in _edge_pairs(plan))
        assert _attempt_rows(path) == attempts_before
    finally:
        await writer.aclose()

    reopened = _read(path)
    old = _node(reopened, _B)
    assert old.status is NodeStatus.SUPERSEDED
    assert old.superseded_by_node_id == receipt.new_node_id
    assert old.attempts_used == 4
    assert _node(reopened, receipt.new_node_id).status is NodeStatus.PENDING
    assert reopened.topology.baseline_nodes == 10
    assert reopened.topology.gross_added == 2
    assert _attempt_rows(path) == attempts_before


@pytest.mark.thread_unsafe
def test_cycle_is_refused_and_both_sides_roll_back(tmp_path: Path) -> None:
    asyncio.run(_cycle_refusal(tmp_path))


async def _cycle_refusal(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    replace = ReplaceNode(uow)
    try:
        _ = await _frozen_with_exhausted_cap(writer, uow)
        await writer.submit(lambda connection: _add_self_loop(connection))
        before = _read(path)
        assert (_B, _B) in _edge_pairs(before)

        with pytest.raises(AconsoleError) as cycle:
            _ = await replace.replace(_human(), _B, _replacement_draft())
        assert cycle.value.code is ErrorCode.PLAN_CYCLE
        assert cycle.value.details["cycle"] == ("D", "D")

        after = _read(path)
        assert _node(after, _B).status is NodeStatus.BLOCKED
        assert _node(after, _B).superseded_by_node_id is None
        assert "D" not in after.nodes_by_key
        assert _edge_pairs(after) == _edge_pairs(before)

        await writer.submit(lambda connection: _remove_self_loop(connection))
        receipt = await replace.replace(_human(), _B, _replacement_draft())
        assert _edge_pairs(_read(path)) == {
            (_A, receipt.new_node_id),
            (receipt.new_node_id, _C),
        }
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_mid_transaction_failure_rolls_back_both_nodes_and_edges(
    tmp_path: Path,
) -> None:
    asyncio.run(_failure_rollback(tmp_path))


async def _failure_rollback(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    replace = ReplaceNode(uow)
    try:
        _ = await _frozen_with_exhausted_cap(writer, uow)
        await writer.submit(lambda connection: _seed_attempts(connection))
        before = _read(path)
        attempts_before = _attempt_rows(path)
        await writer.submit(lambda connection: _add_failing_trigger(connection))

        with pytest.raises(sqlite3.IntegrityError, match="second replacement edge"):
            _ = await replace.replace(_human(), _B, _replacement_draft())

        after = _read(path)
        assert _node(after, _B).status is NodeStatus.BLOCKED
        assert _node(after, _B).superseded_by_node_id is None
        assert _node(after, _B).fence == 0
        assert "D" not in after.nodes_by_key
        assert _edge_pairs(after) == _edge_pairs(before)
        assert after.topology.baseline_nodes == 10
        assert after.topology.gross_added == 2
        assert _attempt_rows(path) == attempts_before

        await writer.submit(lambda connection: _drop_failing_trigger(connection))
        receipt = await replace.replace(_human(), _B, _replacement_draft())
        assert _edge_pairs(_read(path)) == {
            (_A, receipt.new_node_id),
            (receipt.new_node_id, _C),
        }
        assert _node(_read(path), _B).status is NodeStatus.SUPERSEDED
    finally:
        await writer.aclose()


async def _frozen_with_exhausted_cap(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
) -> FrozenPlan:
    await writer.submit(lambda connection: save_plan(connection, _draft()))
    frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), _edges())
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.baseline_nodes == 10
    add = RegisterPlanAddition(uow)
    first = await add.execute(_human(), _PLAN, 1)
    second = await add.execute(_human(), _PLAN, 1)
    assert (first.gross_added, second.gross_added) == (1, 2)
    with pytest.raises(AconsoleError) as exhausted:
        _ = await add.execute(_human(), _PLAN, 1)
    assert exhausted.value.code is ErrorCode.PLAN_FROZEN
    assert "max 2" in exhausted.value.message
    return frozen


def _seed_attempts(connection: sqlite3.Connection) -> None:
    for attempt_no, attempt_id in enumerate(_ATTEMPTS, start=1):
        connection.execute(
            " ".join(
                (
                    "INSERT INTO node_attempts (",
                    "attempt_id, node_id, attempt_no, base_oid,",
                    "contract_sha256, status, failure_reason,",
                    "started_at_epoch_ms, ended_at_epoch_ms)",
                    "VALUES (?, ?, ?, ?, ?, 'failed', ?, ?, ?)",
                ),
            ),
            (
                attempt_id,
                _B,
                attempt_no,
                _BASE_OID,
                _CONTRACT,
                "fixture_failure",
                _NOW_MS,
                _NOW_MS + attempt_no,
            ),
        ).close()


def _add_self_loop(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO plan_edges (src_node_id, dst_node_id, kind) VALUES (?, ?, 'blocks')",
        (_B, _B),
    ).close()


def _remove_self_loop(connection: sqlite3.Connection) -> None:
    connection.execute(
        "DELETE FROM plan_edges WHERE src_node_id = ? AND dst_node_id = ?",
        (_B, _B),
    ).close()


def _add_failing_trigger(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        """
        CREATE TRIGGER fail_second_replacement_edge
        BEFORE INSERT ON plan_edges
        WHEN (SELECT COUNT(*) FROM plan_edges) >= 1
        BEGIN
            SELECT RAISE(ABORT, 'second replacement edge failed');
        END
        """
    ).close()


def _drop_failing_trigger(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TRIGGER fail_second_replacement_edge").close()


def _draft() -> PlanAggregate:
    nodes = (
        _node_row_for(_A, "A", "src/a.py"),
        _node_row_for(
            _B,
            "B",
            "src/b.py",
            status=NodeStatus.BLOCKED,
            attempts_used=4,
        ),
        _node_row_for(_C, "C", "src/c.py"),
        *(
            _node_row_for(node_id, f"F{index}", f"src/f{index}.py")
            for index, node_id in enumerate(_FILLERS)
        ),
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H07 replacement"),
        nodes=nodes,
        edges=_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node_row_for(
    node_id: str,
    node_key: str,
    path: str,
    *,
    status: NodeStatus = NodeStatus.PENDING,
    attempts_used: int = 0,
) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=node_key,
        level=1,
        paths=(path,),
        title=node_key,
        status=status,
        max_attempts=4,
        attempts_used=attempts_used,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return tuple(
        FreezeContractItem(node.node_key, node.level, node.paths) for node in _draft().nodes
    )


def _edges() -> tuple[PlanEdge, ...]:
    return (PlanEdge(_A, _B, "blocks"), PlanEdge(_B, _C, "blocks"))


def _replacement_draft() -> DraftNode:
    return DraftNode(
        key="D",
        level=1,
        paths=("src/d.py",),
        title="D",
        description="replacement for B",
        artifact_paths=("reports/h07-d.md",),
    )


def _node(plan: PlanAggregate, node_id: str) -> PlanNode:
    node = plan.by_id(node_id)
    assert node is not None
    return node


def _edge_pairs(plan: PlanAggregate) -> set[tuple[str, str]]:
    return {(edge.src_node_id, edge.dst_node_id) for edge in plan.edges}


def _node_row(path: Path, node_id: str) -> tuple[object, ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(_OLD_ROW, (node_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw):
        raise AssertionError("expected one node row")
    status, superseded, attempts, fence = raw
    if not isinstance(status, str) or not isinstance(attempts, int) or not isinstance(fence, int):
        raise AssertionError("expected typed node row values")
    return (status, superseded, attempts, fence)


def _attempt_rows(path: Path) -> tuple[tuple[object, ...], ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(
            " ".join(
                (
                    "SELECT attempt_id, attempt_no, status FROM node_attempts",
                    "WHERE node_id = ? ORDER BY attempt_no",
                ),
            ),
            (_B,),
        )
        try:
            raw_rows: list[object] = list(cursor.fetchall())
        finally:
            cursor.close()
    finally:
        connection.close()
    rows: list[tuple[object, ...]] = []
    for item in raw_rows:
        if not _is_row(item):
            raise AssertionError("expected one attempt row")
        rows.append(item)
    return tuple(rows)


def _read(path: Path) -> PlanAggregate:
    connection = open_project_reader(path)
    try:
        plan = load_plan(connection, _PROJECT, _PLAN)
    finally:
        connection.close()
    assert plan is not None
    return plan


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
