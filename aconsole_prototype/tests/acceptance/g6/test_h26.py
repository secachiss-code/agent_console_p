"""H26: choose one compatible ready L1 node and hand it to the claim.

The real state database, the published writer, H01 freeze, H02 projection, and
H03 claim are used. A ready node at the head of a longer blocking chain wins
over a shorter one even when the shorter node key sorts first. Equal priorities
fall back to the stable node key, so the same plan always dispatches the same
node. An empty projection returns ``None`` without calling the claim or writing
a row. Two schedulers that start from the same node produce one lease; the
loser reloads the projection and returns ``None``. A selected node that loses
readiness before the commit is treated as a candidate conflict and the
projection is reloaded a bounded number of times.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.claim_node import LeaseReceipt
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.schedule_ready_node import (
    DEFAULT_CLAIM_ATTEMPTS,
    ScheduleReadyNode,
    select_ready_node,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h26"
_PLAN = "pln_h26"
_A = "nod_h26_a"
_B = "nod_h26_b"
_C = "nod_h26_c"
_D = "nod_h26_d"
_E = "nod_h26_e"
_F = "nod_h26_f"
_TAB_A = "tab_h26_a"
_TAB_B = "tab_h26_b"
_BOOT_A = "boot_h26_a"
_BOOT_B = "boot_h26_b"
_CONTRACT = "a" * 64
_NOW_MS = 1_700_000_000_000

_SELECT_NODES = " ".join(
    (
        "SELECT node_key, status, fence, lease_id, lease_tab_id,",
        "attempts_used, version",
        "FROM plan_nodes WHERE plan_id = ? ORDER BY node_key",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str
    boot_id: str | None = None
    actor: ActorRole = ActorRole.HUMAN


def _human(tab_id: str = _TAB_A, boot_id: str | None = _BOOT_A) -> _Principal:
    return _Principal(_PROJECT, tab_id, boot_id)


@dataclass(slots=True)
class _CountingUow:
    """Delegate to the real writer while counting claim attempts."""

    inner: SqlitePlanUnitOfWork
    claims: int = 0

    @property
    def project_id(self) -> str:
        return self.inner.project_id

    async def load_plan(self, plan_id: str) -> PlanAggregate | None:
        return await self.inner.load_plan(plan_id)

    async def compare_and_set_claim(
        self,
        node_id: str,
        expected_version: int,
        lease_id: str,
        tab_id: str,
        boot_id: str | None = None,
    ) -> LeaseReceipt:
        self.claims += 1
        return await self.inner.compare_and_set_claim(
            node_id,
            expected_version,
            lease_id,
            tab_id,
            boot_id,
        )


class _ScriptedUow:
    """Replay plans and claims so a lost readiness race is deterministic."""

    def __init__(
        self,
        plans: tuple[PlanAggregate, ...],
        conflicts: frozenset[str],
        receipt_tab_id: str,
        receipt_boot_id: str | None,
    ) -> None:
        self.project_id: str = _PROJECT
        self._plans: tuple[PlanAggregate, ...] = plans
        self._conflicts: frozenset[str] = conflicts
        self._receipt_tab_id: str = receipt_tab_id
        self._receipt_boot_id: str | None = receipt_boot_id
        self.load_calls: int = 0
        self.claim_calls: list[tuple[str, int]] = []
        self.lease_ids: list[str] = []

    async def load_plan(self, plan_id: str) -> PlanAggregate | None:
        assert plan_id == _PLAN
        index = min(self.load_calls, len(self._plans) - 1)
        self.load_calls += 1
        return self._plans[index]

    async def compare_and_set_claim(
        self,
        node_id: str,
        expected_version: int,
        lease_id: str,
        tab_id: str,
        boot_id: str | None = None,
    ) -> LeaseReceipt:
        self.claim_calls.append((node_id, expected_version))
        self.lease_ids.append(lease_id)
        assert tab_id == self._receipt_tab_id
        assert boot_id == self._receipt_boot_id
        if node_id in self._conflicts:
            raise _version_conflict(node_id)
        node = _find_node(self._plans[-1], node_id)
        return LeaseReceipt(
            node_id=node.node_id,
            plan_id=_PLAN,
            node_key=node.node_key,
            lease_id=lease_id,
            fence=1,
            tab_id=tab_id,
            boot_id=boot_id,
            expires_at=time.time() + 900.0,
            attempts_used=1,
            status=NodeStatus.IN_PROGRESS,
            version=expected_version + 1,
        )


@pytest.mark.thread_unsafe
def test_longer_remaining_path_wins_and_empty_queue_is_a_noop(tmp_path: Path) -> None:
    asyncio.run(_longer_path_wins(tmp_path))


async def _longer_path_wins(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    scheduler = ScheduleReadyNode(uow)
    try:
        await _freeze(writer, uow, _priority_nodes(), _priority_edges())
        projected = await _read_plan(uow)
        selected = select_ready_node(projected)
        assert selected is not None
        assert selected.node_key == "A"

        first = await scheduler.schedule(_human(), _PLAN, _TAB_A)
        assert first is not None
        assert first.node_key == "A"
        assert first.node_id == _A
        assert first.fence == 1
        assert first.attempts_used == 1
        assert first.version == 1
        assert first.tab_id == _TAB_A
        assert first.boot_id == _BOOT_A
        assert first.status is NodeStatus.IN_PROGRESS
        rows = _rows(path)
        assert _node_row(rows, "A")[1] == NodeStatus.IN_PROGRESS.value
        assert _node_row(rows, "A")[3] == first.lease_id
        assert _node_row(rows, "B")[1] == NodeStatus.PENDING.value
        assert _node_row(rows, "B")[2] == 0

        second = await scheduler.schedule(_human(), _PLAN, _TAB_A)
        assert second is not None
        assert second.node_key == "B"
        assert second.fence == 1
        assert second.version == 1

        counting = _CountingUow(uow)
        before = _rows(path)
        empty = await ScheduleReadyNode(counting).schedule(_human(), _PLAN, _TAB_A)
        assert empty is None
        assert counting.claims == 0
        assert _rows(path) == before
        assert _node_row(before, "C")[1] == NodeStatus.PENDING.value
        assert _node_row(before, "D")[1] == NodeStatus.PENDING.value
        assert _node_row(before, "E")[1] == NodeStatus.PENDING.value
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_equal_priority_uses_the_stable_node_key(tmp_path: Path) -> None:
    asyncio.run(_tie_is_deterministic(tmp_path))


async def _tie_is_deterministic(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        nodes = _tie_nodes()
        await _freeze(writer, uow, nodes, _tie_edges())
        frozen = await _read_plan(uow)
        first = select_ready_node(frozen)
        second = select_ready_node(frozen)
        assert first is not None
        assert second is not None
        assert first.node_key == "A"
        assert second.node_key == "A"
        reversed_plan = replace(frozen, nodes=tuple(reversed(frozen.nodes)))
        reversed_selection = select_ready_node(reversed_plan)
        assert reversed_selection is not None
        assert reversed_selection.node_key == "A"

        receipt = await ScheduleReadyNode(uow).schedule(_human(), _PLAN, _TAB_A)
        assert receipt is not None
        assert receipt.node_key == "A"
        assert receipt.node_id == _A
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_two_schedulers_do_not_grant_two_leases_for_one_node(tmp_path: Path) -> None:
    asyncio.run(_concurrent_schedulers(tmp_path))


async def _concurrent_schedulers(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        await _freeze(writer, uow, _single_chain_nodes(), _single_chain_edges())
        first = ScheduleReadyNode(uow)
        second = ScheduleReadyNode(uow)
        outcomes = await asyncio.gather(
            first.schedule(_human(_TAB_A, _BOOT_A), _PLAN, _TAB_A),
            second.schedule(_human(_TAB_B, _BOOT_B), _PLAN, _TAB_B),
            return_exceptions=True,
        )
        receipts = [item for item in outcomes if isinstance(item, LeaseReceipt)]
        assert all(item is None or isinstance(item, LeaseReceipt) for item in outcomes)
        assert len(receipts) == 1
        winner = receipts[0]
        assert winner.node_key == "A"
        assert winner.fence == 1
        assert winner.attempts_used == 1
        rows = _rows(path)
        assert _node_row(rows, "A")[1] == NodeStatus.IN_PROGRESS.value
        assert _node_row(rows, "A")[2] == 1
        assert _node_row(rows, "A")[3] == winner.lease_id
        assert _node_row(rows, "A")[4] == winner.tab_id
        assert _node_row(rows, "A")[5] == 1
        assert _node_row(rows, "A")[6] == 1
        assert _node_row(rows, "B")[1] == NodeStatus.PENDING.value

        before = _rows(path)
        repeated = await first.schedule(_human(_TAB_A, _BOOT_A), _PLAN, _TAB_A)
        assert repeated is None
        assert _rows(path) == before
    finally:
        await writer.aclose()


def test_candidate_conflict_reloads_and_claims_the_next_ready_node() -> None:
    asyncio.run(_retry_candidate_conflict())


async def _retry_candidate_conflict() -> None:
    plan = _frozen_plan(_priority_nodes(), _priority_edges())
    claimed_a = replace(
        _find_node(plan, _A),
        status=NodeStatus.IN_PROGRESS,
        lease_id="lease_h26_other",
        lease_tab_id="tab_h26_other",
        lease_expires_at=time.time() + 600.0,
        fence=1,
        attempts_used=1,
        version=1,
    )
    next_plan = replace(
        plan,
        nodes=tuple(claimed_a if node.node_id == _A else node for node in plan.nodes),
    )
    uow = _ScriptedUow((plan, next_plan), frozenset((_A,)), _TAB_A, _BOOT_A)
    scheduler = ScheduleReadyNode(uow, max_claim_attempts=3)

    receipt = await scheduler.schedule(_human(), _PLAN, _TAB_A)

    assert receipt is not None
    assert receipt.node_id == _B
    assert receipt.node_key == "B"
    assert uow.load_calls == 2
    assert uow.claim_calls == [(_A, 0), (_B, 0)]
    assert len(set(uow.lease_ids)) == 2


def test_persistent_candidate_conflict_is_bounded() -> None:
    asyncio.run(_persistent_conflict_is_bounded())


async def _persistent_conflict_is_bounded() -> None:
    plan = _frozen_plan(_priority_nodes(), _priority_edges())
    uow = _ScriptedUow((plan,), frozenset((_A,)), _TAB_A, _BOOT_A)
    scheduler = ScheduleReadyNode(uow)

    with pytest.raises(AconsoleError) as caught:
        _ = await scheduler.schedule(_human(), _PLAN, _TAB_A)

    assert caught.value.code == ErrorCode.NODE_VERSION_CONFLICT
    assert uow.load_calls == DEFAULT_CLAIM_ATTEMPTS
    assert len(uow.claim_calls) == DEFAULT_CLAIM_ATTEMPTS
    assert all(node_id == _A for node_id, _ in uow.claim_calls)


def _priority_nodes() -> tuple[PlanNode, ...]:
    return (
        _node(_A, "A", "src/h26/a.py"),
        _node(_B, "B", "src/h26/b.py"),
        _node(_C, "C", "src/h26/c.py"),
        _node(_D, "D", "src/h26/d.py"),
        _node(_E, "E", "src/h26/e.py"),
    )


def _priority_edges() -> tuple[PlanEdge, ...]:
    return (
        PlanEdge(_A, _C, "blocks"),
        PlanEdge(_C, _D, "blocks"),
        PlanEdge(_B, _E, "blocks"),
    )


def _tie_nodes() -> tuple[PlanNode, ...]:
    return (
        _node(_B, "B", "src/h26/tie_b.py"),
        _node(_F, "F", "src/h26/tie_f.py"),
        _node(_A, "A", "src/h26/tie_a.py"),
        _node(_E, "E", "src/h26/tie_e.py"),
    )


def _tie_edges() -> tuple[PlanEdge, ...]:
    return (
        PlanEdge(_A, _E, "blocks"),
        PlanEdge(_B, _F, "blocks"),
    )


def _single_chain_nodes() -> tuple[PlanNode, ...]:
    return (
        _node(_A, "A", "src/h26/single_a.py"),
        _node(_B, "B", "src/h26/single_b.py"),
    )


def _single_chain_edges() -> tuple[PlanEdge, ...]:
    return (PlanEdge(_A, _B, "blocks"),)


def _node(node_id: str, key: str, path: str) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=key,
        level=1,
        paths=(path,),
        title=key,
        status=NodeStatus.PENDING,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _frozen_plan(nodes: tuple[PlanNode, ...], edges: tuple[PlanEdge, ...]) -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H26 scheduler",
            phase=TopologyPhase.FROZEN,
            contract_sha256=_CONTRACT,
        ),
        nodes=nodes,
        edges=edges,
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _items(nodes: tuple[PlanNode, ...]) -> tuple[FreezeContractItem, ...]:
    return tuple(FreezeContractItem(node.node_key, node.level, node.paths) for node in nodes)


async def _freeze(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    nodes: tuple[PlanNode, ...],
    edges: tuple[PlanEdge, ...],
) -> None:
    draft = PlanAggregate(
        topology=PlanTopology(_PLAN, "H26 scheduler"),
        nodes=nodes,
        edges=edges,
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
    await writer.submit(lambda connection: save_plan(connection, draft))
    frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(nodes), edges)
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.contract_sha256 is not None


async def _read_plan(uow: SqlitePlanUnitOfWork) -> PlanAggregate:
    plan = await uow.load_plan(_PLAN)
    assert plan is not None
    return plan


def _find_node(plan: PlanAggregate, node_id: str) -> PlanNode:
    node = plan.by_id(node_id)
    assert node is not None
    return node


def _version_conflict(node_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.NODE_VERSION_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=f"node '{node_id}' changed version before the claim",
        details={"check": "version", "node_id": node_id},
    )


def _node_row(rows: tuple[tuple[object, ...], ...], key: str) -> tuple[object, ...]:
    for row in rows:
        if row[0] == key:
            return row
    raise AssertionError(f"missing node row {key}")


def _rows(path: Path) -> tuple[tuple[object, ...], ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(_SELECT_NODES, (_PLAN,))
        try:
            rows: list[tuple[object, ...]] = []
            while True:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
                if raw is None:
                    break
                if not _is_row(raw):
                    raise AssertionError("expected tuple node rows")
                rows.append(raw)
        finally:
            cursor.close()
    finally:
        connection.close()
    return tuple(rows)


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
