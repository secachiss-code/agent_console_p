"""H08: reconcile unfinished L2 attempts from a previous daemon boot.

The real state database, the published writer, the H01 freeze, and the H03
claim are used throughout. Three independent nodes are claimed: one by a
previous boot, one by a legacy caller whose stored lease boot id is NULL, and
one by the boot that is starting now. Each node gets a running attempt and each
attempt gets a successful gate receipt. Recovery must abandon exactly the two
stale attempts, return those nodes to the queue, clear their leases, and leave
the current-boot lease, every receipt, and every operation replay untouched.
A second recovery is a strict no-op. A trigger that fails the second attempt
update proves that the first abandoned row and node are rolled back together.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard, cast

import pytest

from application.use_cases.claim_node import ClaimNode, LeaseReceipt
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.recover_attempts import RecoverAttempts
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import (
    ActorRole,
    AttemptStatus,
    NodeStatus,
    TopologyPhase,
)
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import load_plan, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h08"
_OTHER_PROJECT = "prj_h08_other"
_PLAN = "pln_h08"
_OLD = "nod_h08_old"
_LEGACY = "nod_h08_legacy"
_LIVE = "nod_h08_live"
_ATT_OLD = "att_h08_old"
_ATT_LEGACY = "att_h08_legacy"
_ATT_LIVE = "att_h08_live"
_RCPT_OLD = "rcp_h08_old"
_RCPT_LIVE = "rcp_h08_live"
_OLD_BOOT = "boot_h08_old"
_CURRENT_BOOT = "boot_h08_current"
_TAB_OLD = "tab_h08_old"
_TAB_LEGACY = "tab_h08_legacy"
_TAB_LIVE = "tab_h08_live"
_LEASE_OLD = "lease_h08_old"
_LEASE_LEGACY = "lease_h08_legacy"
_LEASE_LIVE = "lease_h08_live"
_BASE_OID = "a" * 40
_NOW_MS = 1_700_000_000_000

_NODE_ROW = " ".join(
    (
        "SELECT status, fence, lease_id, lease_tab_id, lease_boot_id,",
        "lease_expires_at_epoch_ms, attempts_used, version",
        "FROM plan_nodes WHERE node_id = ?",
    )
)
_ATTEMPT_ROW = " ".join(
    (
        "SELECT status, ended_at_epoch_ms, failure_reason",
        "FROM node_attempts WHERE attempt_id = ?",
    )
)
_RECEIPT_ROWS = " ".join(
    (
        "SELECT receipt_id, attempt_id, tier, verified_commit_oid,",
        "state_hash, passed, output_log, created_at_epoch_ms",
        "FROM gate_receipts ORDER BY receipt_id",
    )
)
_REPLAY_COUNT = "SELECT COUNT(*) FROM operation_replays"


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str
    boot_id: str | None = None
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT, _TAB_LIVE, _CURRENT_BOOT, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_previous_boot_is_abandoned_once_and_current_boot_survives(
    tmp_path: Path,
) -> None:
    asyncio.run(_boot_recovery(tmp_path))


async def _boot_recovery(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    recover = RecoverAttempts(uow)
    try:
        contract, _claims = await _claimed_plan(writer, uow)
        await writer.submit(lambda connection: _seed_rows(connection, contract))

        old_before = _node_row(path, _OLD)
        legacy_before = _node_row(path, _LEGACY)
        live_before = _node_row(path, _LIVE)
        attempts_before = _attempt_rows(path)
        receipts_before = _receipt_rows(path)
        replays_before = _count(path, _REPLAY_COUNT)
        assert attempts_before[_ATT_OLD][0] == AttemptStatus.RUNNING.value
        assert attempts_before[_ATT_LIVE][0] == AttemptStatus.RUNNING.value
        assert len(receipts_before) == 2

        with pytest.raises(AconsoleError) as foreign:
            _ = await recover.recover(_OTHER_PROJECT, _CURRENT_BOOT)
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"
        assert _node_row(path, _OLD) == old_before
        assert _attempt_rows(path) == attempts_before

        with pytest.raises(AconsoleError) as invalid:
            _ = await recover.recover(_PROJECT, "")
        assert invalid.value.code is ErrorCode.INVALID_PARAMS
        assert invalid.value.details["check"] == "boot_id"
        assert _node_row(path, _OLD) == old_before

        summary = await recover.recover(_PROJECT, _CURRENT_BOOT)
        assert summary.project_id == _PROJECT
        assert summary.boot_id == _CURRENT_BOOT
        assert summary.scanned == 2
        assert summary.abandoned == 2
        assert summary.count == 2
        assert summary.changed
        assert summary.attempt_ids == (_ATT_LEGACY, _ATT_OLD)
        assert set(summary.node_ids) == {_OLD, _LEGACY}
        assert {item.node_status for item in summary.attempts} == {NodeStatus.PENDING}

        old_after = _node_row(path, _OLD)
        legacy_after = _node_row(path, _LEGACY)
        for before, after, node_id in (
            (old_before, old_after, _OLD),
            (legacy_before, legacy_after, _LEGACY),
        ):
            assert before[0] == NodeStatus.IN_PROGRESS.value
            assert after[0] == NodeStatus.PENDING.value
            assert after[1] == before[1]
            assert after[2] is None
            assert after[3] is None
            assert after[4] is None
            assert after[5] == 0
            assert after[6] == before[6]
            assert _integer(after[7]) == _integer(before[7]) + 1
            assert _node(path, node_id).status is NodeStatus.PENDING
            assert _node(path, node_id).lease_id is None

        assert _node_row(path, _LIVE) == live_before
        assert _node_row(path, _LIVE)[0] == NodeStatus.IN_PROGRESS.value
        assert _node_row(path, _LIVE)[4] == _CURRENT_BOOT

        attempts_after = _attempt_rows(path)
        for attempt_id in (_ATT_OLD, _ATT_LEGACY):
            status, ended, reason = attempts_after[attempt_id]
            assert status == AttemptStatus.ABANDONED.value
            assert isinstance(ended, int)
            assert ended >= _NOW_MS
            assert reason == "boot_recovered"
        assert attempts_after[_ATT_LIVE] == attempts_before[_ATT_LIVE]
        assert _receipt_rows(path) == receipts_before
        assert _count(path, _REPLAY_COUNT) == replays_before

        second = await recover.recover(_PROJECT, _CURRENT_BOOT)
        assert second.scanned == 0
        assert second.abandoned == 0
        assert not second.changed
        assert second.attempts == ()
        assert _node_row(path, _OLD) == old_after
        assert _node_row(path, _LEGACY) == legacy_after
        assert _node_row(path, _LIVE) == live_before
        assert _attempt_rows(path) == attempts_after
        assert _receipt_rows(path) == receipts_before
        assert _count(path, _REPLAY_COUNT) == replays_before
    finally:
        await writer.aclose()

    _ = _read(path)
    assert _node(path, _OLD).status is NodeStatus.PENDING
    assert _node(path, _LEGACY).status is NodeStatus.PENDING
    assert _node(path, _LIVE).status is NodeStatus.IN_PROGRESS
    assert _attempt_rows(path)[_ATT_OLD][0] == AttemptStatus.ABANDONED.value
    assert _attempt_rows(path)[_ATT_LIVE][0] == AttemptStatus.RUNNING.value


@pytest.mark.thread_unsafe
def test_failure_on_one_attempt_rolls_back_the_whole_batch(tmp_path: Path) -> None:
    asyncio.run(_rollback(tmp_path))


async def _rollback(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    recover = RecoverAttempts(uow)
    try:
        contract, _claims = await _claimed_plan(writer, uow)
        await writer.submit(lambda connection: _seed_rows(connection, contract))
        await writer.submit(lambda connection: _fail_second_attempt(connection))
        old_before = _node_row(path, _OLD)
        legacy_before = _node_row(path, _LEGACY)
        attempts_before = _attempt_rows(path)

        with pytest.raises(sqlite3.IntegrityError):
            _ = await recover.recover(_PROJECT, _CURRENT_BOOT)

        assert _node_row(path, _OLD) == old_before
        assert _node_row(path, _LEGACY) == legacy_before
        assert _attempt_rows(path) == attempts_before

        await writer.submit(lambda connection: _drop_failure_trigger(connection))
        summary = await recover.recover(_PROJECT, _CURRENT_BOOT)
        assert summary.abandoned == 2
        assert _node_row(path, _OLD)[0] == NodeStatus.PENDING.value
        assert _node_row(path, _LEGACY)[0] == NodeStatus.PENDING.value
        assert _attempt_row(path, _ATT_OLD)[0] == AttemptStatus.ABANDONED.value
        assert _attempt_row(path, _ATT_LEGACY)[0] == AttemptStatus.ABANDONED.value
    finally:
        await writer.aclose()


async def _claimed_plan(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
) -> tuple[str, tuple[LeaseReceipt, LeaseReceipt, LeaseReceipt]]:
    await writer.submit(lambda connection: save_plan(connection, _draft()))
    frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), ())
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.contract_sha256 is not None
    claim = ClaimNode(uow)
    old = await claim.claim(
        _Principal(_PROJECT, _TAB_OLD, _OLD_BOOT),
        _OLD,
        0,
        _LEASE_OLD,
    )
    legacy = await claim.claim(
        _Principal(_PROJECT, _TAB_LEGACY, None),
        _LEGACY,
        0,
        _LEASE_LEGACY,
    )
    live = await claim.claim(
        _Principal(_PROJECT, _TAB_LIVE, _CURRENT_BOOT),
        _LIVE,
        0,
        _LEASE_LIVE,
    )
    assert old.boot_id == _OLD_BOOT
    assert legacy.boot_id is None
    assert live.boot_id == _CURRENT_BOOT
    return frozen.contract_sha256, (old, legacy, live)


def _seed_rows(connection: sqlite3.Connection, contract: str) -> None:
    for node_id, attempt_id, attempt_no in (
        (_OLD, _ATT_OLD, 1),
        (_LEGACY, _ATT_LEGACY, 1),
        (_LIVE, _ATT_LIVE, 1),
    ):
        connection.execute(
            " ".join(
                (
                    "INSERT INTO node_attempts (",
                    "attempt_id, node_id, attempt_no, base_oid,",
                    "contract_sha256, status, started_at_epoch_ms)",
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ),
            ),
            (
                attempt_id,
                node_id,
                attempt_no,
                _BASE_OID,
                contract,
                AttemptStatus.RUNNING.value,
                _NOW_MS,
            ),
        ).close()
    for receipt_id, attempt_id, passed, stamp in (
        (_RCPT_OLD, _ATT_OLD, 1, _NOW_MS + 1),
        (_RCPT_LIVE, _ATT_LIVE, 1, _NOW_MS + 2),
    ):
        connection.execute(
            " ".join(
                (
                    "INSERT INTO gate_receipts (",
                    "receipt_id, attempt_id, tier, verified_commit_oid,",
                    "state_hash, passed, output_log, created_at_epoch_ms)",
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ),
            ),
            (
                receipt_id,
                attempt_id,
                2,
                "b" * 40,
                "c" * 64,
                passed,
                "h08 green",
                stamp,
            ),
        ).close()


def _fail_second_attempt(connection: sqlite3.Connection) -> None:
    connection.execute(
        " ".join(
            (
                "CREATE TRIGGER h08_fail_second",
                "BEFORE UPDATE ON node_attempts",
                "WHEN OLD.attempt_id = 'att_h08_old'",
                "BEGIN SELECT RAISE(ABORT, 'h08 injected failure'); END",
            ),
        ),
    ).close()


def _drop_failure_trigger(connection: sqlite3.Connection) -> None:
    connection.execute("DROP TRIGGER h08_fail_second").close()


def _draft() -> PlanAggregate:
    nodes = tuple(
        PlanNode(
            node_id=node_id,
            plan_id=_PLAN,
            node_key=node_key,
            level=1,
            paths=(f"src/{node_key.lower()}.py",),
            title=node_key,
            status=NodeStatus.PENDING,
            created_at_epoch_ms=_NOW_MS,
            updated_at_epoch_ms=_NOW_MS,
        )
        for node_id, node_key in (
            (_OLD, "OLD"),
            (_LEGACY, "LEGACY"),
            (_LIVE, "LIVE"),
        )
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H08 boot recovery"),
        nodes=nodes,
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return tuple(
        FreezeContractItem(node_key, 1, (f"src/{node_key.lower()}.py",))
        for node_key in ("OLD", "LEGACY", "LIVE")
    )


def _node(path: Path, node_id: str) -> PlanNode:
    plan = _read(path)
    node = plan.by_id(node_id)
    assert node is not None
    return node


def _node_row(path: Path, node_id: str) -> tuple[object, ...]:
    return _one(path, _NODE_ROW, (node_id,))


def _attempt_row(path: Path, attempt_id: str) -> tuple[object, ...]:
    return _one(path, _ATTEMPT_ROW, (attempt_id,))


def _attempt_rows(path: Path) -> dict[str, tuple[object, ...]]:
    return {
        attempt_id: _attempt_row(path, attempt_id)
        for attempt_id in (_ATT_OLD, _ATT_LEGACY, _ATT_LIVE)
    }


def _receipt_rows(path: Path) -> list[tuple[object, ...]]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(_RECEIPT_ROWS)
        try:
            raw: object = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_rows(raw):
        raise AssertionError("expected receipt rows")
    return raw


def _count(path: Path, sql: str) -> int:
    row = _one(path, sql, ())
    value = row[0]
    if not isinstance(value, int):
        raise AssertionError("expected an integer count")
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


def _is_rows(value: object) -> TypeGuard[list[tuple[object, ...]]]:
    if not isinstance(value, list):
        return False
    for item in cast(list[object], value):
        if not isinstance(item, tuple):
            return False
    return True


def _integer(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssertionError("expected an integer")
    return value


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
