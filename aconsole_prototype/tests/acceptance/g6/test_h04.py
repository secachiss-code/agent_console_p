"""H04: renew only the live lease of the current fence.

A real state database, the published writer, the H01 freeze, and the H03 claim
are used. A fake clock owns the lease timeline, so the test can move from a live
lease to its exact deadline without sleeping. A heartbeat before the deadline
extends the expiry, keeps the fence, owner, boot, and status, and advances the
row version once. Heartbeats at the deadline, after the deadline, with a stale
fence, or from another owner or boot are refused and leave the stored row
byte-for-byte unchanged.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.claim_node import ClaimNode
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.heartbeat_node import HeartbeatNode
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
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

_PROJECT = "prj_h04"
_OTHER_PROJECT = "prj_h04_other"
_PLAN = "pln_h04"
_NODE = "nod_h04"
_TAB = "tab_h04"
_OTHER_TAB = "tab_h04_other"
_LEASE = "lease_h04"
_BOOT = "boot_h04"
_OTHER_BOOT = "boot_h04_other"
_NOW_MS = 1_700_000_000_000
_START = 10_000.0
_INITIAL_EXPIRY = _START + 60.0
_LIVE_NOW = _START + 10.0
_FIRST_EXPIRY = _LIVE_NOW + 900.0

_SELECT_NODE = " ".join(
    (
        "SELECT status, fence, lease_id, lease_tab_id, lease_boot_id,",
        "lease_expires_at_epoch_ms, attempts_used, version, updated_at_epoch_ms",
        "FROM plan_nodes WHERE node_id = ?",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str
    boot_id: str | None = None
    actor: ActorRole = ActorRole.HUMAN


@dataclass(slots=True)
class _FakeClock:
    now: float

    def monotonic(self) -> float:
        return self.now


def _human(tab_id: str = _TAB, boot_id: str | None = _BOOT) -> _Principal:
    return _Principal(_PROJECT, tab_id, boot_id)


@pytest.mark.thread_unsafe
def test_heartbeat_extends_before_deadline_and_refuses_the_boundary(
    tmp_path: Path,
) -> None:
    asyncio.run(_heartbeat_lifecycle(tmp_path))


async def _heartbeat_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    clock = _FakeClock(_LIVE_NOW)
    heartbeat = HeartbeatNode(uow, clock)
    try:
        await _freeze(writer, uow)
        claimed = await ClaimNode(uow).claim(_human(), _NODE, 0, _LEASE)
        assert claimed.fence == 1
        assert claimed.status is NodeStatus.IN_PROGRESS
        assert claimed.tab_id == _TAB
        assert claimed.boot_id == _BOOT

        # Move the claimed lease onto the fake clock's timeline.
        await writer.submit(lambda connection: _arm_lease(connection, _INITIAL_EXPIRY))
        armed = _row(path, _NODE)
        assert armed[5] == int(round(_INITIAL_EXPIRY * 1000.0))

        renewed = await heartbeat.heartbeat(_human(), _NODE, claimed.fence)
        assert renewed.node_id == _NODE
        assert renewed.fence == claimed.fence
        assert renewed.lease_id == _LEASE
        assert renewed.tab_id == _TAB
        assert renewed.boot_id == _BOOT
        assert renewed.status is NodeStatus.IN_PROGRESS
        assert renewed.expires_at == _FIRST_EXPIRY
        assert renewed.version == claimed.version + 1

        extended = _row(path, _NODE)
        assert extended[0] == NodeStatus.IN_PROGRESS.value
        assert extended[1] == claimed.fence
        assert extended[2] == _LEASE
        assert extended[3] == _TAB
        assert extended[4] == _BOOT
        assert extended[5] == int(round(_FIRST_EXPIRY * 1000.0))
        assert extended[6] == claimed.attempts_used
        assert extended[7] == claimed.version + 1

        # The deadline itself is already outside the lease contract.
        clock.now = _FIRST_EXPIRY
        await _refused(heartbeat, _human(), claimed.fence, ErrorCode.LEASE_EXPIRED, path, extended)

        clock.now = _FIRST_EXPIRY + 0.001
        await _refused(heartbeat, _human(), claimed.fence, ErrorCode.LEASE_EXPIRED, path, extended)

        # A stale fence is refused even while the stored lease is still live.
        clock.now = _LIVE_NOW + 10.0
        await _refused(
            heartbeat,
            _human(),
            claimed.fence - 1,
            ErrorCode.LEASE_STALE_FENCE,
            path,
            extended,
        )

        # Another owner or daemon boot cannot renew the same lease.
        await _refused(
            heartbeat,
            _human(_OTHER_TAB, _BOOT),
            claimed.fence,
            ErrorCode.LEASE_EXPIRED,
            path,
            extended,
        )
        await _refused(
            heartbeat,
            _human(_TAB, _OTHER_BOOT),
            claimed.fence,
            ErrorCode.LEASE_EXPIRED,
            path,
            extended,
        )

        with pytest.raises(AconsoleError) as foreign:
            _ = await heartbeat.heartbeat(_Principal(_OTHER_PROJECT, _TAB, _BOOT), _NODE, 1)
        assert foreign.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert _row(path, _NODE) == extended

        # The untouched live lease is still renewable after the refusals.
        still_live = await heartbeat.heartbeat(_human(), _NODE, claimed.fence)
        assert still_live.expires_at == clock.now + 900.0
        assert still_live.version == claimed.version + 2
        final = _row(path, _NODE)
        assert final[1] == claimed.fence
        assert final[2] == _LEASE
        assert final[5] == int(round(still_live.expires_at * 1000.0))
        assert final[7] == claimed.version + 2
    finally:
        await writer.aclose()

    reopened = _read(path).by_id(_NODE)
    assert reopened is not None
    assert reopened.status is NodeStatus.IN_PROGRESS
    assert reopened.fence == 1
    assert reopened.lease_id == _LEASE
    assert reopened.lease_tab_id == _TAB
    assert reopened.lease_boot_id == _BOOT
    assert reopened.version == 3


async def _refused(
    heartbeat: HeartbeatNode,
    principal: _Principal,
    fence: int,
    code: ErrorCode,
    path: Path,
    before: tuple[object, ...],
) -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = await heartbeat.heartbeat(principal, _NODE, fence)
    assert caught.value.code == code
    assert _row(path, _NODE) == before


async def _freeze(writer: SqliteWriterThread, uow: SqlitePlanUnitOfWork) -> None:
    await writer.submit(lambda connection: save_plan(connection, _draft()))
    frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), ())
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.contract_sha256 is not None


def _draft() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H04 heartbeat"),
        nodes=(
            PlanNode(
                node_id=_NODE,
                plan_id=_PLAN,
                node_key="N",
                level=1,
                paths=("src/h04.py",),
                title="N",
                status=NodeStatus.PENDING,
                created_at_epoch_ms=_NOW_MS,
                updated_at_epoch_ms=_NOW_MS,
            ),
        ),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return (FreezeContractItem("N", 1, ("src/h04.py",)),)


def _arm_lease(connection: sqlite3.Connection, expires_at: float) -> None:
    plan = load_plan(connection, _PROJECT, _PLAN)
    assert plan is not None
    node = plan.by_id(_NODE)
    assert node is not None
    node.lease_expires_at = expires_at
    save_plan(connection, plan, _PROJECT)


def _row(path: Path, node_id: str) -> tuple[object, ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(_SELECT_NODE, (node_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw):
        raise AssertionError("expected one row")
    return raw


def _read(path: Path) -> PlanAggregate:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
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
