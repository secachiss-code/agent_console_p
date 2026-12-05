"""H17: return an eligible node to the ready queue.

The real state database, the published writer, the H02 readiness projection,
the H03 claim, the H04 heartbeat, and the H05 L2 submission are used
throughout. A blocked node still has attempt budget and one running attempt.
The operator returns it: the node becomes PENDING with a cleared lease and an
advanced fence, the running attempt becomes abandoned without losing the two
failed rows, and the node is immediately visible to the ready projection.

A delayed heartbeat and a delayed L2 submission with the previous fence are
refused. A node whose attempt budget is spent stays blocked and unchanged, as
does a terminal node, a missing node, a stale version, an agent caller, and a
foreign project.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.claim_node import ClaimNode
from application.use_cases.heartbeat_node import HeartbeatNode
from application.use_cases.list_ready_nodes import list_ready
from application.use_cases.return_node_to_queue import ReturnNodeToQueue
from application.use_cases.submit_node_step import SubmitNodeStep
from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import (
    ActorRole,
    AttemptStatus,
    L2StepCursor,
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

_PROJECT = "prj_h17"
_OTHER_PROJECT = "prj_h17_other"
_PLAN = "pln_h17"
_REQUEUE = "nod_h17_requeue"
_EXHAUSTED = "nod_h17_exhausted"
_DONE = "nod_h17_done"
_MISSING = "nod_h17_missing"
_TAB = "tab_h17"
_BOOT = "boot_h17"
_OLD_LEASE = "lease_h17_old"
_NEW_LEASE = "lease_h17_new"
_OLD_BOOT = "boot_h17_old"
_ATT_1 = "att_h17_1"
_ATT_2 = "att_h17_2"
_ATT_3 = "att_h17_3"
_ATTEMPT = "att_h17_4"
_CONTRACT = "c" * 64
_NOW_MS = 1_700_000_000_000
_EXPIRY = 1_700_000_600.0
_VERSION = 5
_EXHAUSTED_VERSION = 2
_DONE_VERSION = 3
_BASE_OID = "a" * 40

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


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str = _TAB
    boot_id: str | None = _BOOT
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_operator_returns_blocked_node_and_old_fence_is_dead(tmp_path: Path) -> None:
    asyncio.run(_return_lifecycle(tmp_path))


async def _return_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    command = ReturnNodeToQueue(uow)
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection))

        before = _node_row(path, _REQUEUE)
        attempts_before = _attempt_rows(path, _REQUEUE)
        assert before[0] == NodeStatus.BLOCKED.value
        assert before[1] == 7
        assert before[6] == 3
        assert before[8] == _VERSION
        assert [row[2] for row in attempts_before] == [
            AttemptStatus.FAILED.value,
            AttemptStatus.FAILED.value,
            AttemptStatus.RUNNING.value,
        ]

        with pytest.raises(AconsoleError) as agent:
            _ = await command.return_to_queue(
                _Principal(_PROJECT, actor=ActorRole.AGENT),
                _REQUEUE,
                _VERSION,
            )
        assert agent.value.code is ErrorCode.ROLE_FORBIDDEN
        assert agent.value.details["check"] == "actor"
        assert _node_row(path, _REQUEUE) == before
        assert _attempt_rows(path, _REQUEUE) == attempts_before

        with pytest.raises(AconsoleError) as foreign:
            _ = await command.return_to_queue(
                _Principal(_OTHER_PROJECT),
                _REQUEUE,
                _VERSION,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"
        assert _node_row(path, _REQUEUE) == before
        assert _attempt_rows(path, _REQUEUE) == attempts_before

        for bad_version in (-1, True, "5"):
            with pytest.raises(AconsoleError) as invalid:
                _ = await command.return_to_queue(
                    _human(),
                    _REQUEUE,
                    bad_version,  # pyright: ignore[reportArgumentType]
                )
            assert invalid.value.code is ErrorCode.INVALID_PARAMS
            assert invalid.value.details["check"] == "expected_version"
            assert _node_row(path, _REQUEUE) == before

        with pytest.raises(AconsoleError) as stale:
            _ = await command.return_to_queue(_human(), _REQUEUE, _VERSION - 1)
        assert stale.value.code is ErrorCode.NODE_VERSION_CONFLICT
        assert _node_row(path, _REQUEUE) == before
        assert _attempt_rows(path, _REQUEUE) == attempts_before

        snapshot = await command.return_to_queue(_human(), _REQUEUE, _VERSION)
        assert snapshot.node_id == _REQUEUE
        assert snapshot.node_key == "REQUEUE"
        assert snapshot.status is NodeStatus.PENDING
        assert snapshot.queued
        assert snapshot.returned_to_queue
        assert snapshot.fence == 8
        assert snapshot.previous_fence == 7
        assert snapshot.fence_revoked
        assert snapshot.previous_fence_invalid
        assert snapshot.attempts_used == 3
        assert snapshot.max_attempts == 4
        assert snapshot.version == _VERSION + 1
        assert snapshot.lease_id is None
        assert snapshot.lease_tab_id is None
        assert snapshot.lease_boot_id is None
        assert snapshot.lease_expires_at == 0.0
        assert snapshot.lease_revoked
        assert snapshot.released_attempt_ids == (_ATT_3,)
        assert snapshot.attempt_id == _ATT_3
        assert snapshot.released_attempts == 1

        committed = _node_row(path, _REQUEUE)
        assert committed[0] == NodeStatus.PENDING.value
        assert committed[1] == 8
        assert committed[2] is None
        assert committed[3] is None
        assert committed[4] is None
        assert committed[5] == 0
        assert committed[6] == 3
        assert committed[7] == 4
        assert committed[8] == _VERSION + 1

        attempts_after = _attempt_rows(path, _REQUEUE)
        assert attempts_after[0] == attempts_before[0]
        assert attempts_after[1] == attempts_before[1]
        assert attempts_after[2][0] == _ATT_3
        assert attempts_after[2][1] == 3
        assert attempts_after[2][2] == AttemptStatus.ABANDONED.value
        assert attempts_after[2][3] is not None
        assert attempts_after[2][4] == "returned_to_queue"

        plan = await _load(writer, _PLAN)
        ready = list_ready(plan)
        assert [node.node_id for node in ready] == [_REQUEUE]
        assert ready[0].status is NodeStatus.PENDING
        assert ready[0].lease_id is None

        heartbeat = HeartbeatNode(uow)
        with pytest.raises(AconsoleError) as late_heartbeat:
            _ = await heartbeat.heartbeat(_human(), _REQUEUE, 7)
        assert late_heartbeat.value.code is ErrorCode.LEASE_EXPIRED
        assert _node_row(path, _REQUEUE) == committed
        assert _attempt_rows(path, _REQUEUE) == attempts_after

        claimed = await ClaimNode(uow).claim(_human(), _REQUEUE, _VERSION + 1, _NEW_LEASE)
        assert claimed.status is NodeStatus.IN_PROGRESS
        assert claimed.fence == 9
        assert claimed.attempts_used == 4
        assert claimed.version == _VERSION + 2
        await writer.submit(
            lambda connection: _seed_attempt(
                connection,
                _ATTEMPT,
                4,
                AttemptStatus.RUNNING,
            )
        )
        submit = SubmitNodeStep(uow)
        with pytest.raises(AconsoleError) as late_step:
            _ = await submit.submit(
                _human(),
                _ATTEMPT,
                snapshot.fence,
                "req_h17_stale",
                StepSubmission(L2StepCursor.SPEC, "d" * 64),
            )
        assert late_step.value.code is ErrorCode.LEASE_STALE_FENCE
        assert late_step.value.details["check"] == "fence"
        assert _block_count(path) == 0

        with pytest.raises(AconsoleError) as replay:
            _ = await command.return_to_queue(_human(), _REQUEUE, _VERSION)
        assert replay.value.code is ErrorCode.NODE_VERSION_CONFLICT
    finally:
        await writer.aclose()

    reopened = _load_sync(path, _PLAN)
    node = reopened.by_id(_REQUEUE)
    assert node is not None
    assert node.fence == 9
    assert node.attempts_used == 4


@pytest.mark.thread_unsafe
def test_exhausted_terminal_and_missing_nodes_are_refused(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    command = ReturnNodeToQueue(SqlitePlanUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection))
        exhausted_before = _node_row(path, _EXHAUSTED)
        exhausted_attempts = _attempt_rows(path, _EXHAUSTED)
        done_before = _node_row(path, _DONE)

        with pytest.raises(AconsoleError) as exhausted:
            _ = await command.return_to_queue(
                _human(),
                _EXHAUSTED,
                _EXHAUSTED_VERSION,
            )
        assert exhausted.value.code is ErrorCode.ATTEMPTS_EXHAUSTED
        assert exhausted.value.details["check"] == "attempts"
        assert _node_row(path, _EXHAUSTED) == exhausted_before
        assert _attempt_rows(path, _EXHAUSTED) == exhausted_attempts

        with pytest.raises(AconsoleError) as terminal:
            _ = await command.return_to_queue(_human(), _DONE, _DONE_VERSION)
        assert terminal.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert terminal.value.details["check"] == "status"
        assert _node_row(path, _DONE) == done_before

        with pytest.raises(AconsoleError) as missing:
            _ = await command.return_to_queue(_human(), _MISSING, 0)
        assert missing.value.code is ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "node_scope"
        assert _node_row(path, _EXHAUSTED) == exhausted_before
    finally:
        await writer.aclose()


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
    _seed_attempt(connection, _ATT_1, 1, AttemptStatus.FAILED, node_id=_REQUEUE)
    _seed_attempt(connection, _ATT_2, 2, AttemptStatus.FAILED, node_id=_REQUEUE)
    _seed_attempt(connection, _ATT_3, 3, AttemptStatus.RUNNING, node_id=_REQUEUE)
    for attempt_no in range(1, 5):
        _seed_attempt(
            connection,
            f"att_h17_exhausted_{attempt_no}",
            attempt_no,
            AttemptStatus.FAILED,
            node_id=_EXHAUSTED,
        )


def _seed_attempt(
    connection: sqlite3.Connection,
    attempt_id: str,
    attempt_no: int,
    status: AttemptStatus = AttemptStatus.FAILED,
    *,
    node_id: str = _REQUEUE,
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
            _BASE_OID,
            _CONTRACT,
            status.value,
            None if status is AttemptStatus.RUNNING else "fixture_failure",
            _NOW_MS,
            ended,
        ),
    ).close()


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H17 return to queue",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=3,
            contract_sha256=_CONTRACT,
        ),
        nodes=(
            _node(
                _REQUEUE,
                "REQUEUE",
                NodeStatus.BLOCKED,
                attempts_used=3,
                fence=7,
                version=_VERSION,
                leased=True,
            ),
            _node(
                _EXHAUSTED,
                "EXHAUSTED",
                NodeStatus.BLOCKED,
                attempts_used=4,
                fence=11,
                version=_EXHAUSTED_VERSION,
                leased=True,
            ),
            _node(
                _DONE,
                "DONE",
                NodeStatus.DONE,
                attempts_used=1,
                fence=2,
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
        lease_id=_OLD_LEASE if leased else None,
        lease_tab_id=_TAB if leased else None,
        lease_boot_id=_OLD_BOOT if leased else None,
        lease_expires_at=_EXPIRY if leased else 0.0,
        title=node_key,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node_row(path: Path, node_id: str) -> tuple[object, ...]:
    return _one(path, _NODE_ROW, (node_id,))


def _attempt_rows(path: Path, node_id: str) -> tuple[tuple[object, ...], ...]:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(_ATTEMPT_ROWS, (node_id,))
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


def _block_count(path: Path) -> int:
    row = _one(path, "SELECT COUNT(*) FROM node_step_blocks", ())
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
