"""H19: approve a VERIFYING node only with its matching passing receipt.

The real state database, the published writer, the D20 attempt history, and the
stored gate receipts are used throughout. A VERIFYING node has an old failed
attempt and the current running attempt. Receipts exist for both attempts, a
failed receipt, a wrong-tier receipt, and a receipt of another node.

The operator can approve only with the passing Tier 2 receipt of the current
attempt whose state hash equals the expected hash. An old attempt receipt, a
different hash, a failed receipt, a wrong profile tier, a foreign receipt, a
missing receipt, a non-verifying node, an agent, and a foreign project are all
refused without changing the node. The first matching approval moves the node
to DONE exactly once; repeating it is refused and keeps the same version.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.approve_verifying import ApproveVerifying
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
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
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, WriterEvent

_PROJECT = "prj_h19"
_OTHER_PROJECT = "prj_h19_other"
_PLAN = "pln_h19"
_VERIFY = "nod_h19_verify"
_DONE = "nod_h19_done"
_MISSING = "nod_h19_missing"
_TAB = "tab_h19"
_BOOT = "boot_h19"
_LEASE = "lease_h19"
_OLD_ATTEMPT = "att_h19_old"
_CURRENT_ATTEMPT = "att_h19_current"
_DONE_ATTEMPT = "att_h19_done"
_OLD_RECEIPT = "rcp_h19_old"
_CURRENT_RECEIPT = "rcp_h19_current"
_FAILED_RECEIPT = "rcp_h19_failed"
_WRONG_TIER_RECEIPT = "rcp_h19_wrong_tier"
_DONE_RECEIPT = "rcp_h19_done"
_DONE_COMMIT = "b" * 40
_CONTRACT = "c" * 64
_OLD_HASH = "a" * 64
_CURRENT_HASH = "d" * 64
_NOW_MS = 1_700_000_000_000
_VERSION = 5
_DONE_VERSION = 3

_NODE_ROW = " ".join(
    (
        "SELECT status, fence, lease_id, lease_tab_id, lease_boot_id,",
        "lease_expires_at_epoch_ms, attempts_used, max_attempts, version,",
        "updated_at_epoch_ms FROM plan_nodes WHERE node_id = ?",
    )
)
_ATTEMPT_ROWS = " ".join(
    (
        "SELECT attempt_id, attempt_no, status, ended_at_epoch_ms,",
        "failure_reason FROM node_attempts WHERE node_id = ?",
        "ORDER BY attempt_no, attempt_id",
    )
)
_RECEIPT_ROWS = " ".join(
    (
        "SELECT receipt_id, attempt_id, tier, verified_commit_oid,",
        "state_hash, passed, output_log, created_at_epoch_ms",
        "FROM gate_receipts ORDER BY receipt_id",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_current_passing_receipt_approves_verifying_node_once(tmp_path: Path) -> None:
    asyncio.run(_approve_lifecycle(tmp_path))


async def _approve_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    journal: list[WriterEvent] = []
    writer = _writer(path, journal)
    command = ApproveVerifying(SqlitePlanUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection))
        await writer.submit(lambda connection: _seed_receipts(connection))

        before = _node_row(path, _VERIFY)
        done_before = _node_row(path, _DONE)
        attempts_before = _attempt_rows(path, _VERIFY)
        receipts_before = _receipt_rows(path)
        assert before[0] == "verifying"
        assert before[1] == 8
        assert before[2] == _LEASE
        assert before[4] == _BOOT
        assert before[5] == 0
        assert before[6] == 2
        assert before[8] == _VERSION
        assert [row[2] for row in attempts_before] == ["failed", "running"]
        assert len(receipts_before) == 5

        journal.clear()
        with pytest.raises(AconsoleError) as agent:
            _ = await command.approve(
                _Principal(_PROJECT, actor=ActorRole.AGENT),
                _VERIFY,
                _CURRENT_RECEIPT,
                _CURRENT_HASH,
            )
        assert agent.value.code is ErrorCode.ROLE_FORBIDDEN
        assert agent.value.details["check"] == "actor"
        assert journal == []

        with pytest.raises(AconsoleError) as foreign:
            _ = await command.approve(
                _Principal(_OTHER_PROJECT),
                _VERIFY,
                _CURRENT_RECEIPT,
                _CURRENT_HASH,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"
        assert journal == []

        for bad_node in ("", "bad\x00node"):
            with pytest.raises(AconsoleError) as node:
                _ = await command.approve(_human(), bad_node, _CURRENT_RECEIPT, _CURRENT_HASH)
            assert node.value.code is ErrorCode.INVALID_PARAMS
            assert node.value.details["check"] == "node_id"
        for bad_receipt in ("", "bad\x00receipt"):
            with pytest.raises(AconsoleError) as receipt:
                _ = await command.approve(_human(), _VERIFY, bad_receipt, _CURRENT_HASH)
            assert receipt.value.code is ErrorCode.INVALID_PARAMS
            assert receipt.value.details["check"] == "receipt_id"
        for bad_hash in ("", _OLD_HASH.upper(), "a" * 63, "z" * 64):
            with pytest.raises(AconsoleError) as digest:
                _ = await command.approve(_human(), _VERIFY, _CURRENT_RECEIPT, bad_hash)
            assert digest.value.code is ErrorCode.INVALID_PARAMS
            assert digest.value.details["check"] == "expected_hash"
        assert journal == []
        assert _node_row(path, _VERIFY) == before
        assert _attempt_rows(path, _VERIFY) == attempts_before

        with pytest.raises(AconsoleError) as missing_node:
            _ = await command.approve(
                _human(),
                _MISSING,
                _CURRENT_RECEIPT,
                _CURRENT_HASH,
            )
        assert missing_node.value.code is ErrorCode.INVALID_PARAMS
        assert missing_node.value.details["check"] == "node_scope"

        with pytest.raises(AconsoleError) as old_receipt:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _OLD_RECEIPT,
                _OLD_HASH,
            )
        assert old_receipt.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert old_receipt.value.details["check"] == "attempt"
        assert old_receipt.value.details["receipt_attempt_id"] == _OLD_ATTEMPT
        assert _node_row(path, _VERIFY) == before
        assert _attempt_rows(path, _VERIFY) == attempts_before

        with pytest.raises(AconsoleError) as old_hash:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _OLD_RECEIPT,
                _CURRENT_HASH,
            )
        assert old_hash.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert old_hash.value.details["check"] == "state_hash"

        with pytest.raises(AconsoleError) as current_wrong_hash:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _CURRENT_RECEIPT,
                _OLD_HASH,
            )
        assert current_wrong_hash.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert current_wrong_hash.value.details["check"] == "state_hash"

        with pytest.raises(AconsoleError) as failed:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _FAILED_RECEIPT,
                _CURRENT_HASH,
            )
        assert failed.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert failed.value.details["check"] == "passed"

        with pytest.raises(AconsoleError) as profile:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _WRONG_TIER_RECEIPT,
                _CURRENT_HASH,
            )
        assert profile.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert profile.value.details["check"] == "profile"
        assert profile.value.details["expected_tier"] == 2

        with pytest.raises(AconsoleError) as foreign_receipt:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _DONE_RECEIPT,
                _CURRENT_HASH,
            )
        assert foreign_receipt.value.code is ErrorCode.INVALID_PARAMS
        assert foreign_receipt.value.details["check"] == "receipt_scope"

        with pytest.raises(AconsoleError) as absent_receipt:
            _ = await command.approve(
                _human(),
                _VERIFY,
                "rcp_h19_missing",
                _CURRENT_HASH,
            )
        assert absent_receipt.value.code is ErrorCode.INVALID_PARAMS
        assert absent_receipt.value.details["check"] == "receipt_scope"

        with pytest.raises(AconsoleError) as done_status:
            _ = await command.approve(
                _human(),
                _DONE,
                _CURRENT_RECEIPT,
                _CURRENT_HASH,
            )
        assert done_status.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert done_status.value.details["check"] == "status"
        assert _node_row(path, _DONE) == done_before
        assert _node_row(path, _VERIFY) == before
        assert _attempt_rows(path, _VERIFY) == attempts_before
        assert _receipt_rows(path) == receipts_before

        journal.clear()
        snapshot = await command.approve(
            _human(),
            _VERIFY,
            _CURRENT_RECEIPT,
            _CURRENT_HASH,
        )
        assert snapshot.node_id == _VERIFY
        assert snapshot.node_key == "VERIFY"
        assert snapshot.plan_id == _PLAN
        assert snapshot.status.value == "done"
        assert snapshot.approved
        assert snapshot.is_approved
        assert snapshot.status_text == "done"
        assert snapshot.previous_status.value == "verifying"
        assert snapshot.fence == 8
        assert snapshot.attempts_used == 2
        assert snapshot.max_attempts == 4
        assert snapshot.version == _VERSION + 1
        assert snapshot.lease_id == _LEASE
        assert snapshot.lease_tab_id == _TAB
        assert snapshot.lease_boot_id == _BOOT
        assert snapshot.lease_expires_at == 0.0
        assert snapshot.receipt_id == _CURRENT_RECEIPT
        assert snapshot.expected_hash == _CURRENT_HASH
        assert snapshot.receipt_state_hash == _CURRENT_HASH
        assert snapshot.receipt_tier == 2
        assert snapshot.attempt_id == _CURRENT_ATTEMPT
        assert snapshot.receipt_matched
        assert snapshot.changed
        assert snapshot.approved_at_epoch_ms == snapshot.updated_at_epoch_ms
        assert journal == ["accepted", "commit"]

        committed = _node_row(path, _VERIFY)
        assert committed[0] == "done"
        assert committed[1] == 8
        assert committed[2] == _LEASE
        assert committed[3] == _TAB
        assert committed[4] == _BOOT
        assert committed[5] == 0
        assert committed[6] == 2
        assert committed[7] == 4
        assert committed[8] == _VERSION + 1
        assert committed[9] == snapshot.updated_at_epoch_ms
        assert _attempt_rows(path, _VERIFY) == attempts_before
        assert _receipt_rows(path) == receipts_before

        plan = await _load(writer, _PLAN)
        assert plan.nodes_by_key["VERIFY"].status.value == "done"
        assert plan.nodes_by_key["DONE"].status.value == "done"

        with pytest.raises(AconsoleError) as repeat:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _CURRENT_RECEIPT,
                _CURRENT_HASH,
            )
        assert repeat.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert repeat.value.details["check"] == "status"
        assert _node_row(path, _VERIFY) == committed
        assert _attempt_rows(path, _VERIFY) == attempts_before
        assert _receipt_rows(path) == receipts_before
    finally:
        await writer.aclose()

    reopened = _load_sync(path, _PLAN)
    node = reopened.by_id(_VERIFY)
    assert node is not None
    assert node.status.value == "done"
    assert node.version == _VERSION + 1
    assert _node_row(path, _VERIFY)[0] == "done"
    assert _attempt_rows(path, _VERIFY)[1][2] == "running"


@pytest.mark.thread_unsafe
def test_restart_keeps_receipt_attempt_boundary_and_single_transition(
    tmp_path: Path,
) -> None:
    asyncio.run(_restart_boundary(tmp_path))


async def _restart_boundary(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection))
        await writer.submit(lambda connection: _seed_receipts(connection))
        before = _node_row(path, _VERIFY)
    finally:
        await writer.aclose()

    restarted = _writer(path)
    command = ApproveVerifying(SqlitePlanUnitOfWork(_PROJECT, restarted))
    try:
        with pytest.raises(AconsoleError) as old:
            _ = await command.approve(
                _human(),
                _VERIFY,
                _OLD_RECEIPT,
                _OLD_HASH,
            )
        assert old.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert old.value.details["check"] == "attempt"
        assert _node_row(path, _VERIFY) == before

        snapshot = await command.approve(
            _human(),
            _VERIFY,
            _CURRENT_RECEIPT,
            _CURRENT_HASH,
        )
        assert snapshot.status.value == "done"
        assert snapshot.version == _VERSION + 1
        committed = _node_row(path, _VERIFY)
        assert committed[0] == "done"
        assert committed[8] == _VERSION + 1
    finally:
        await restarted.aclose()

    again = _writer(path)
    again_command = ApproveVerifying(SqlitePlanUnitOfWork(_PROJECT, again))
    try:
        with pytest.raises(AconsoleError) as repeat:
            _ = await again_command.approve(
                _human(),
                _VERIFY,
                _CURRENT_RECEIPT,
                _CURRENT_HASH,
            )
        assert repeat.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert repeat.value.details["check"] == "status"
        assert _node_row(path, _VERIFY) == committed
    finally:
        await again.aclose()


async def _load(writer: SqliteWriterThread, plan_id: str) -> PlanAggregate:
    plan = await writer.submit(lambda connection: load_plan(connection, _PROJECT, plan_id))
    assert plan is not None
    return plan


def _load_sync(path: Path, plan_id: str) -> PlanAggregate:
    connection = open_project_reader(path)
    try:
        plan = load_plan(connection, _PROJECT, plan_id)
    finally:
        connection.close()
    assert plan is not None
    return plan


def _seed_attempts(connection: sqlite3.Connection) -> None:
    _seed_attempt(connection, _OLD_ATTEMPT, _VERIFY, 1, AttemptStatus.FAILED)
    _seed_attempt(connection, _CURRENT_ATTEMPT, _VERIFY, 2, AttemptStatus.RUNNING)
    _seed_attempt(connection, _DONE_ATTEMPT, _DONE, 1, AttemptStatus.PASSED)


def _seed_attempt(
    connection: sqlite3.Connection,
    attempt_id: str,
    node_id: str,
    attempt_no: int,
    status: AttemptStatus,
) -> None:
    ended = None if status is AttemptStatus.RUNNING else _NOW_MS + attempt_no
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
            _DONE_COMMIT,
            _CONTRACT,
            status.value,
            None if status is AttemptStatus.RUNNING else "fixture_gate",
            _NOW_MS,
            ended,
        ),
    ).close()


def _seed_receipts(connection: sqlite3.Connection) -> None:
    _seed_receipt(connection, _OLD_RECEIPT, _OLD_ATTEMPT, 2, _OLD_HASH, 1)
    _seed_receipt(connection, _CURRENT_RECEIPT, _CURRENT_ATTEMPT, 2, _CURRENT_HASH, 1)
    _seed_receipt(connection, _FAILED_RECEIPT, _CURRENT_ATTEMPT, 2, _CURRENT_HASH, 0)
    _seed_receipt(connection, _WRONG_TIER_RECEIPT, _CURRENT_ATTEMPT, 1, _CURRENT_HASH, 1)
    _seed_receipt(connection, _DONE_RECEIPT, _DONE_ATTEMPT, 2, _CURRENT_HASH, 1)


def _seed_receipt(
    connection: sqlite3.Connection,
    receipt_id: str,
    attempt_id: str,
    tier: int,
    state_hash: str,
    passed: int,
) -> None:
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
            tier,
            _DONE_COMMIT,
            state_hash,
            passed,
            "h19 fixture receipt",
            _NOW_MS,
        ),
    ).close()


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H19 approve verifying",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=2,
            contract_sha256=_CONTRACT,
        ),
        nodes=(
            _node(
                _VERIFY,
                "VERIFY",
                NodeStatus.VERIFYING,
                attempts_used=2,
                fence=8,
                version=_VERSION,
                leased=True,
            ),
            _node(
                _DONE,
                "DONE",
                NodeStatus.DONE,
                attempts_used=1,
                fence=3,
                version=_DONE_VERSION,
            ),
        ),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node(
    node_id: str,
    node_key: str,
    status: NodeStatus,
    *,
    attempts_used: int,
    fence: int,
    version: int,
    leased: bool = False,
) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=node_key,
        level=1,
        paths=(f"src/{node_id}.py",),
        status=status,
        max_attempts=4,
        attempts_used=attempts_used,
        fence=fence,
        version=version,
        lease_id=_LEASE if leased else None,
        lease_tab_id=_TAB if leased else None,
        lease_boot_id=_BOOT if leased else None,
        lease_expires_at=0.0,
        title=node_key,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node_row(path: Path, node_id: str) -> tuple[object, ...]:
    return _one(path, _NODE_ROW, (node_id,))


def _attempt_rows(path: Path, node_id: str) -> tuple[tuple[object, ...], ...]:
    return _rows(path, _ATTEMPT_ROWS, (node_id,))


def _receipt_rows(path: Path) -> tuple[tuple[object, ...], ...]:
    return _rows(path, _RECEIPT_ROWS, ())


def _rows(
    path: Path,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[tuple[object, ...], ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(sql, parameters)
        try:
            raw_rows: list[object] = list(cursor.fetchall())
        finally:
            cursor.close()
    finally:
        connection.close()
    rows: list[tuple[object, ...]] = []
    for item in raw_rows:
        if not _is_row(item):
            raise AssertionError("expected one row")
        rows.append(item)
    return tuple(rows)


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


def _writer(path: Path, journal: list[WriterEvent] | None = None) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer, journal=journal)
    writer.start()
    return writer
