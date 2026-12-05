"""H18: cancel a running node and revoke its live lease.

The real state database, the published writer, the H03 claim, the H04
heartbeat, and the H05 L2 submission are used throughout. A running node has a
live lease, a current fence, and one running attempt. The operator cancels it:
the node becomes CANCELLED with a cleared lease and an advanced fence, the
running attempt becomes abandoned, and one cancellation audit is stored.

A late heartbeat and a late L2 submission with the previous lease are refused.
A repeated cancellation returns the stored snapshot without a second audit or a
new active attempt, including after a writer restart. Terminal nodes, a missing
node, a stale version, an agent caller, and a foreign project are refused
without changing the stored graph.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.cancel_node import CancelNode, NodeSnapshot
from application.use_cases.claim_node import ClaimNode
from application.use_cases.heartbeat_node import HeartbeatNode
from application.use_cases.list_ready_nodes import list_ready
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
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, WriterEvent

_PROJECT = "prj_h18"
_OTHER_PROJECT = "prj_h18_other"
_PLAN = "pln_h18"
_RUNNING = "nod_h18_running"
_DONE = "nod_h18_done"
_MISSING = "nod_h18_missing"
_TAB = "tab_h18"
_BOOT = "boot_h18"
_OLD_LEASE = "lease_h18_old"
_NEW_LEASE = "lease_h18_new"
_ATT_1 = "att_h18_1"
_ATT_2 = "att_h18_2"
_CONTRACT = "c" * 64
_NOW_MS = 1_700_000_000_000
_EXPIRY = 1_700_000_600.0
_VERSION = 5
_DONE_VERSION = 3
_BASE_OID = "a" * 40
_AUDIT_OUTCOME = "SELECT outcome_json FROM operation_replays WHERE operation = 'node.cancel'"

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


@dataclass(slots=True)
class _Audit:
    path: Path
    events: list[NodeSnapshot] = field(default_factory=list)
    observed_statuses: list[NodeStatus] = field(default_factory=list)

    async def node_cancelled(self, snapshot: NodeSnapshot) -> None:
        self.events.append(snapshot)
        self.observed_statuses.append(_node_status(self.path, snapshot.node_id))


def _human() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_operator_cancels_running_node_and_old_lease_is_dead(tmp_path: Path) -> None:
    asyncio.run(_cancel_lifecycle(tmp_path))


async def _cancel_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    journal: list[WriterEvent] = []
    writer = _writer(path, journal)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    audit = _Audit(path)
    command = CancelNode(uow, audit)
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection))

        before = _node_row(path, _RUNNING)
        attempts_before = _attempt_rows(path, _RUNNING)
        done_before = _node_row(path, _DONE)
        assert before[0] == NodeStatus.IN_PROGRESS.value
        assert before[1] == 7
        assert before[2] == _OLD_LEASE
        assert before[6] == 2
        assert before[8] == _VERSION
        assert [row[2] for row in attempts_before] == [
            AttemptStatus.FAILED.value,
            AttemptStatus.RUNNING.value,
        ]
        assert _audit_count(path) == 0

        journal.clear()
        with pytest.raises(AconsoleError) as agent:
            _ = await command.cancel(
                _Principal(_PROJECT, actor=ActorRole.AGENT),
                _RUNNING,
                _VERSION,
            )
        assert agent.value.code is ErrorCode.ROLE_FORBIDDEN
        assert agent.value.details["check"] == "actor"
        assert journal == []
        assert audit.events == []

        with pytest.raises(AconsoleError) as foreign:
            _ = await command.cancel(
                _Principal(_OTHER_PROJECT),
                _RUNNING,
                _VERSION,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"
        assert journal == []
        assert audit.events == []

        for bad_version in (-1, True, "5"):
            with pytest.raises(AconsoleError) as invalid:
                _ = await command.cancel(
                    _human(),
                    _RUNNING,
                    bad_version,  # pyright: ignore[reportArgumentType]
                )
            assert invalid.value.code is ErrorCode.INVALID_PARAMS
            assert invalid.value.details["check"] == "expected_version"
            assert journal == []
            assert _node_row(path, _RUNNING) == before
            assert _attempt_rows(path, _RUNNING) == attempts_before

        with pytest.raises(AconsoleError) as stale:
            _ = await command.cancel(_human(), _RUNNING, _VERSION - 1)
        assert stale.value.code is ErrorCode.NODE_VERSION_CONFLICT
        assert _node_row(path, _RUNNING) == before
        assert _attempt_rows(path, _RUNNING) == attempts_before

        with pytest.raises(AconsoleError) as terminal:
            _ = await command.cancel(_human(), _DONE, _DONE_VERSION)
        assert terminal.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert terminal.value.details["check"] == "status"
        assert _node_row(path, _DONE) == done_before
        assert _audit_count(path) == 0

        with pytest.raises(AconsoleError) as missing:
            _ = await command.cancel(_human(), _MISSING, 0)
        assert missing.value.code is ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "node_scope"
        assert _audit_count(path) == 0

        journal.clear()
        snapshot = await command.cancel(_human(), _RUNNING, _VERSION)
        assert snapshot.node_id == _RUNNING
        assert snapshot.node_key == "RUNNING"
        assert snapshot.status is NodeStatus.CANCELLED
        assert snapshot.cancelled
        assert snapshot.is_cancelled
        assert snapshot.status_text == "cancelled"
        assert snapshot.fence == 8
        assert snapshot.previous_fence == 7
        assert snapshot.fence_revoked
        assert snapshot.previous_fence_invalid
        assert snapshot.attempts_used == 2
        assert snapshot.max_attempts == 4
        assert snapshot.version == _VERSION + 1
        assert snapshot.lease_id is None
        assert snapshot.lease_tab_id is None
        assert snapshot.lease_boot_id is None
        assert snapshot.lease_expires_at == 0.0
        assert snapshot.lease_revoked
        assert snapshot.released_attempt_ids == (_ATT_2,)
        assert snapshot.attempt_id == _ATT_2
        assert snapshot.released_attempts == 1
        assert snapshot.changed
        assert snapshot.created
        assert not snapshot.replayed
        assert snapshot.audit_count == 1
        assert snapshot.cancelled_at_epoch_ms == snapshot.updated_at_epoch_ms
        assert journal == ["accepted", "commit"]
        assert len(audit.events) == 1
        assert audit.events[0] is snapshot
        assert audit.observed_statuses == [NodeStatus.CANCELLED]

        committed = _node_row(path, _RUNNING)
        assert committed[0] == NodeStatus.CANCELLED.value
        assert committed[1] == 8
        assert committed[2] is None
        assert committed[3] is None
        assert committed[4] is None
        assert committed[5] == 0
        assert committed[6] == 2
        assert committed[7] == 4
        assert committed[8] == _VERSION + 1

        attempts_after = _attempt_rows(path, _RUNNING)
        assert attempts_after[0] == attempts_before[0]
        assert attempts_after[1][0] == _ATT_2
        assert attempts_after[1][1] == 2
        assert attempts_after[1][2] == AttemptStatus.ABANDONED.value
        assert attempts_after[1][3] is not None
        assert attempts_after[1][4] == "node_cancelled"
        assert _audit_count(path) == 1
        assert "cancelled" in _audit_outcome(path)

        plan = await _load(writer, _PLAN)
        assert list_ready(plan) == ()
        assert plan.nodes_by_key["RUNNING"].status is NodeStatus.CANCELLED

        heartbeat = HeartbeatNode(uow)
        with pytest.raises(AconsoleError) as late_heartbeat:
            _ = await heartbeat.heartbeat(_human(), _RUNNING, 7)
        assert late_heartbeat.value.code in (
            ErrorCode.LEASE_EXPIRED,
            ErrorCode.LEASE_STALE_FENCE,
        )
        assert _node_row(path, _RUNNING) == committed
        assert _attempt_rows(path, _RUNNING) == attempts_after

        submit = SubmitNodeStep(uow)
        with pytest.raises(AconsoleError) as late_step:
            _ = await submit.submit(
                _human(),
                _ATT_2,
                7,
                "req_h18_stale",
                StepSubmission(L2StepCursor.SPEC, "d" * 64),
            )
        assert late_step.value.code in (
            ErrorCode.LEASE_EXPIRED,
            ErrorCode.LEASE_STALE_FENCE,
            ErrorCode.NODE_TRANSITION_INVALID,
        )
        assert _block_count(path) == 0

        replay = await command.cancel(_human(), _RUNNING, _VERSION)
        assert replay.replayed
        assert not replay.changed
        assert not replay.created
        assert replay.audit_count == 0
        assert replay.status is NodeStatus.CANCELLED
        assert replay.fence == snapshot.fence
        assert replay.version == snapshot.version
        assert replay.released_attempt_ids == snapshot.released_attempt_ids
        assert len(audit.events) == 1
        assert _node_row(path, _RUNNING) == committed
        assert _attempt_rows(path, _RUNNING) == attempts_after
        assert _audit_count(path) == 1

        current_replay = await command.cancel(_human(), _RUNNING, snapshot.version)
        assert current_replay.replayed
        assert current_replay.audit_count == 0
        assert len(audit.events) == 1
        assert _attempt_rows(path, _RUNNING) == attempts_after
        assert _audit_count(path) == 1
    finally:
        await writer.aclose()

    reopened = _load_sync(path, _PLAN)
    node = reopened.by_id(_RUNNING)
    assert node is not None
    assert node.status is NodeStatus.CANCELLED
    assert node.fence == 8
    assert node.attempts_used == 2
    assert _audit_count(path) == 1


@pytest.mark.thread_unsafe
def test_restart_replay_keeps_one_audit_and_never_resumes(tmp_path: Path) -> None:
    asyncio.run(_restart_replay(tmp_path))


async def _restart_replay(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    command = CancelNode(SqlitePlanUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection))
        snapshot = await command.cancel(_human(), _RUNNING, _VERSION)
        committed = _node_row(path, _RUNNING)
        attempts = _attempt_rows(path, _RUNNING)
    finally:
        await writer.aclose()

    restarted = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, restarted)
    audit = _Audit(path)
    replay_command = CancelNode(uow, audit)
    try:
        replay = await replay_command.cancel(_human(), _RUNNING, _VERSION)
        assert replay.replayed
        assert not replay.changed
        assert replay.audit_count == 0
        assert replay.node_id == snapshot.node_id
        assert replay.status is NodeStatus.CANCELLED
        assert replay.fence == snapshot.fence
        assert replay.released_attempt_ids == snapshot.released_attempt_ids
        assert audit.events == []
        assert _node_row(path, _RUNNING) == committed
        assert _attempt_rows(path, _RUNNING) == attempts
        assert _audit_count(path) == 1

        with pytest.raises(AconsoleError) as resume:
            _ = await ClaimNode(uow).claim(
                _human(),
                _RUNNING,
                replay.version,
                _NEW_LEASE,
            )
        assert resume.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert _node_row(path, _RUNNING) == committed
        assert _attempt_rows(path, _RUNNING) == attempts
    finally:
        await restarted.aclose()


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
    _seed_attempt(connection, _ATT_1, 1, AttemptStatus.FAILED)
    _seed_attempt(connection, _ATT_2, 2, AttemptStatus.RUNNING)


def _seed_attempt(
    connection: sqlite3.Connection,
    attempt_id: str,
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
            _RUNNING,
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
            "H18 cancel node",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=2,
            contract_sha256=_CONTRACT,
        ),
        nodes=(
            _node(
                _RUNNING,
                "RUNNING",
                NodeStatus.IN_PROGRESS,
                attempts_used=2,
                fence=7,
                version=_VERSION,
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
        lease_boot_id=_BOOT if leased else None,
        lease_expires_at=_EXPIRY if leased else 0.0,
        title=node_key,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node_row(path: Path, node_id: str) -> tuple[object, ...]:
    return _one(path, _NODE_ROW, (node_id,))


def _node_status(path: Path, node_id: str) -> NodeStatus:
    value = _node_row(path, node_id)[0]
    assert isinstance(value, str)
    return NodeStatus(value)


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


def _audit_count(path: Path) -> int:
    row = _one(
        path,
        "SELECT COUNT(*) FROM operation_replays WHERE operation = 'node.cancel'",
        (),
    )
    value = row[0]
    if not isinstance(value, int):
        raise AssertionError("expected an integer count")
    return value


def _audit_outcome(path: Path) -> str:
    value = _one(path, _AUDIT_OUTCOME, ())[0]
    if not isinstance(value, str):
        raise AssertionError("expected audit outcome text")
    return value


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


def _writer(path: Path, journal: list[WriterEvent] | None = None) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer, journal=journal)
    writer.start()
    return writer
