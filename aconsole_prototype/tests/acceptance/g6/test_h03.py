"""H03: commit a node claim with one atomic fence.

The real state database, the published project writer, and the H01 freeze are
used throughout. A predecessor keeps the first L1 candidate unready. After the
predecessor completes, two tabs claim the same stored version at the same time:
the writer serializes the transactions, so exactly one claim commits, the loser
gets ``NODE_VERSION_CONFLICT``, and the fence advances by one. The winner can
repeat its lease id without another fence. Reopening the node and claiming it
again produces the next fence value. A candidate that stops being ready before
its commit is refused: an active blocking predecessor and an active overlapping
path both leave the candidate row unchanged.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.claim_node import ClaimNode, LeaseReceipt
from application.use_cases.freeze_plan import FreezePlan
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import PlanRepository, load_plan, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h03"
_OTHER_PROJECT = "prj_h03_other"
_PLAN = "pln_h03"
_A = "nod_h03_a"
_B = "nod_h03_b"
_C = "nod_h03_c"
_TAB_A = "tab_h03_a"
_TAB_B = "tab_h03_b"
_TAB_C = "tab_h03_c"
_BLOCKER_TAB = "tab_h03_blocker"
_LEASE_A = "lease_h03_a"
_LEASE_B = "lease_h03_b"
_LEASE_C = "lease_h03_c"
_BLOCKER_LEASE = "lease_h03_blocker"
_BOOT_A = "boot_h03_a"
_BOOT_B = "boot_h03_b"
_BOOT_C = "boot_h03_c"
_NOW_MS = 1_700_000_000_000

_SELECT_NODE = " ".join(
    (
        "SELECT status, fence, lease_id, lease_tab_id, lease_boot_id,",
        "lease_expires_at_epoch_ms, attempts_used, version",
        "FROM plan_nodes WHERE node_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str
    boot_id: str | None = None
    actor: ActorRole = ActorRole.HUMAN


def _human(tab_id: str, boot_id: str | None = None) -> _Principal:
    return _Principal(_PROJECT, tab_id, boot_id, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_concurrent_claims_commit_one_lease_and_grow_fence_once(tmp_path: Path) -> None:
    asyncio.run(_concurrent_claim(tmp_path))


async def _concurrent_claim(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    claim = ClaimNode(uow)
    try:
        await _freeze(writer, uow)

        # B still depends on A, so the claim is refused before a fence exists.
        with pytest.raises(AconsoleError) as blocked:
            _ = await claim.claim(_human(_TAB_A, _BOOT_A), _B, 0, _LEASE_A)
        assert blocked.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert _row(path, _B) == _pending_row()

        await writer.submit(lambda connection: _mark_done(connection, _A))

        first = _human(_TAB_A, _BOOT_A)
        second = _human(_TAB_B, _BOOT_B)
        results = await asyncio.gather(
            claim.claim(first, _B, 0, _LEASE_A),
            claim.claim(second, _B, 0, _LEASE_B),
            return_exceptions=True,
        )
        winners = [item for item in results if isinstance(item, LeaseReceipt)]
        refusals = [item for item in results if isinstance(item, AconsoleError)]
        assert len(winners) == 1
        assert len(refusals) == 1
        assert refusals[0].code == ErrorCode.NODE_VERSION_CONFLICT
        winner = winners[0]
        assert winner.node_id == _B
        assert winner.fence == 1
        assert winner.attempts_used == 1
        assert winner.status is NodeStatus.IN_PROGRESS
        assert winner.version == 1
        assert winner.lease_id in (_LEASE_A, _LEASE_B)
        assert winner.tab_id in (_TAB_A, _TAB_B)
        assert winner.boot_id in (_BOOT_A, _BOOT_B)

        committed = _row(path, _B)
        assert committed[0] == NodeStatus.IN_PROGRESS.value
        assert committed[1] == 1
        assert committed[6] == 1
        assert committed[7] == 1
        assert committed[2] == winner.lease_id
        assert committed[3] == winner.tab_id
        assert committed[4] == winner.boot_id
        assert _row(path, _A)[0] == NodeStatus.DONE.value

        # Repeating the same lease and owner returns the original claim.
        replay_principal = _principal_for(winner)
        replay = await claim.claim(replay_principal, _B, 0, winner.lease_id)
        assert replay.node_id == winner.node_id
        assert replay.fence == winner.fence
        assert replay.lease_id == winner.lease_id
        assert replay.tab_id == winner.tab_id
        assert replay.boot_id == winner.boot_id
        assert replay.attempts_used == winner.attempts_used
        assert replay.status is winner.status
        assert replay.version == winner.version
        assert abs(replay.expires_at - winner.expires_at) < 0.001
        assert _row(path, _B) == committed

        # The next claim after the node returned to pending gets fence 2.
        await writer.submit(_return_to_queue)
        next_receipt = await claim.claim(_human(_TAB_C, _BOOT_C), _B, 1, _LEASE_C)
        assert next_receipt.fence == 2
        assert next_receipt.attempts_used == 2
        assert next_receipt.version == 2
        assert next_receipt.tab_id == _TAB_C
        assert next_receipt.boot_id == _BOOT_C
        assert _row(path, _B)[1] == 2
    finally:
        await writer.aclose()

    reopened = _read(path)
    node = reopened.by_id(_B)
    assert node is not None
    assert node.fence == 2


@pytest.mark.thread_unsafe
def test_candidate_that_stopped_being_ready_is_refused(tmp_path: Path) -> None:
    asyncio.run(_stale_candidate(tmp_path))


async def _stale_candidate(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    claim = ClaimNode(uow)
    try:
        await _freeze(writer, uow)
        await writer.submit(lambda connection: _mark_done(connection, _A))
        await writer.submit(_activate_a)
        before_c = _row(path, _C)
        before_b = _row(path, _B)

        # A became active after B's predecessor completed and overlaps C.
        with pytest.raises(AconsoleError) as unready:
            _ = await claim.claim(_human(_TAB_C, _BOOT_C), _B, 0, _LEASE_C)
        assert unready.value.code == ErrorCode.NODE_TRANSITION_INVALID
        assert _row(path, _B) == before_b

        with pytest.raises(AconsoleError) as overlap:
            _ = await claim.claim(_human(_TAB_C, _BOOT_C), _C, 0, _LEASE_C)
        assert overlap.value.code == ErrorCode.SCOPE_VIOLATION
        assert _row(path, _C) == before_c

        # Completing A makes C ready again, so the fresh claim succeeds.
        await writer.submit(lambda connection: _mark_done(connection, _A))
        receipt = await claim.claim(_human(_TAB_C, _BOOT_C), _C, 0, _LEASE_C)
        assert receipt.fence == 1
        assert receipt.node_id == _C
        assert receipt.status is NodeStatus.IN_PROGRESS
        assert _row(path, _C)[1] == 1
    finally:
        await writer.aclose()


async def _freeze(writer: SqliteWriterThread, uow: SqlitePlanUnitOfWork) -> None:
    await writer.submit(lambda connection: save_plan(connection, _draft()))
    frozen = await FreezePlan(uow).execute(
        _human(_TAB_A, _BOOT_A),
        _PLAN,
        _items(),
        _edges(),
    )
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.contract_sha256 is not None


def _principal_for(receipt: LeaseReceipt) -> _Principal:
    boot = receipt.boot_id
    return _Principal(_PROJECT, receipt.tab_id, boot, ActorRole.AGENT)


def _draft() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H03 claim"),
        nodes=(
            _node(_A, "A", ("src/billing/api.py",)),
            _node(_B, "B", ("src/docs/readme.md",)),
            _node(_C, "C", ("src/billing",)),
        ),
        edges=_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node(node_id: str, key: str, paths: tuple[str, ...]) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=key,
        level=1,
        paths=paths,
        title=key,
        status=NodeStatus.PENDING,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return (
        FreezeContractItem("A", 1, ("src/billing/api.py",)),
        FreezeContractItem("B", 1, ("src/docs/readme.md",)),
        FreezeContractItem("C", 1, ("src/billing",)),
    )


def _edges() -> tuple[PlanEdge, ...]:
    return (PlanEdge(_A, _B, "blocks"),)


def _mark_done(connection: sqlite3.Connection, node_id: str) -> None:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    node = plan.by_id(node_id)
    assert node is not None
    node.status = NodeStatus.DONE
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0
    node.updated_at_epoch_ms = _NOW_MS
    save_plan(connection, plan, _PROJECT)


def _activate_a(connection: sqlite3.Connection) -> None:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    node = plan.by_id(_A)
    assert node is not None
    node.status = NodeStatus.PENDING
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0
    _ = node.claim(_BLOCKER_TAB, _BLOCKER_LEASE)
    node.lease_boot_id = _BOOT_A
    node.updated_at_epoch_ms = _NOW_MS
    save_plan(connection, plan, _PROJECT)


def _return_to_queue(connection: sqlite3.Connection) -> None:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    node = plan.by_id(_B)
    assert node is not None
    node.status = NodeStatus.PENDING
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0
    node.updated_at_epoch_ms = _NOW_MS
    save_plan(connection, plan, _PROJECT)


def _pending_row() -> tuple[object, ...]:
    return (
        NodeStatus.PENDING.value,
        0,
        None,
        None,
        None,
        0,
        0,
        0,
    )


def _row(path: Path, node_id: str) -> tuple[object, ...]:
    return _one(path, _SELECT_NODE, (node_id,))


def _read(path: Path) -> PlanAggregate:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
    assert plan is not None
    return plan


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
