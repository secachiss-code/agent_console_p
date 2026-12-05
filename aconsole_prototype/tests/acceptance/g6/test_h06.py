"""H06: persist a manual accepted exit after four failed attempts.

The real state database, the published writer, and the D20 attempt history are
used throughout. AN-1 is blocked with four failed attempts and AN-2 still
depends on it. An agent, a foreign project, an invalid OID or empty report, a
node with budget left, a done node, and a pending node are all refused without
changing the stored graph. The operator accepts a valid external commit OID and
report reference: the node becomes accepted, keeps all four attempts, and gains
no gate receipt. An identical retry after a writer restart returns the same
receipt and does not add a second recovery audit, while a different OID is
refused.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.recover_node import RecoverNode
from application.use_cases.recover_node_dto import RecoveryReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, AttemptStatus, NodeStatus, TopologyPhase
from infrastructure.persistence.attempt_repository import AttemptRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import load_plan, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, WriterEvent

_PROJECT = "prj_h06"
_OTHER_PROJECT = "prj_h06_other"
_PLAN = "pln_h06"
_BOUNDARY_PLAN = "pln_h06_boundary"
_AN1 = "nod_h06_an1"
_AN2 = "nod_h06_an2"
_BUDGET_NODE = "nod_h06_budget"
_DONE_NODE = "nod_h06_done"
_PENDING_NODE = "nod_h06_pending"
_MISSING_NODE = "nod_h06_missing"
_COMMIT = "a" * 40
_OTHER_COMMIT = "b" * 40
_REPORT = "report://g6/h06/an-1"
_NOW_MS = 1_700_000_000_000
_ATTEMPTS = (
    "att_h06_an1_1",
    "att_h06_an1_2",
    "att_h06_an1_3",
    "att_h06_an1_4",
)
_CONTRACT = "1" * 64

_NODE_ROW = " ".join(
    (
        "SELECT status, accepted_commit_oid, accepted_report_ref,",
        "attempts_used, version, updated_at_epoch_ms",
        "FROM plan_nodes WHERE node_id = ?",
    )
)
_ATTEMPT_ROWS = " ".join(
    (
        "SELECT attempt_id, attempt_no, status FROM node_attempts",
        "WHERE node_id = ? ORDER BY attempt_no",
    )
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_agent_is_rejected_and_operator_accepts_without_gate_receipt(
    tmp_path: Path,
) -> None:
    asyncio.run(_accept_lifecycle(tmp_path))


async def _accept_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    journal: list[WriterEvent] = []
    writer = _writer(path, journal)
    recover = RecoverNode(SqlitePlanUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(lambda connection: _seed_attempts(connection, _AN1, _ATTEMPTS))
        before = _node_row(path, _AN1)
        attempts_before = _attempt_rows(path, _AN1)
        assert len(attempts_before) == 4
        assert _node_row(path, _AN2)[0] == NodeStatus.PENDING.value
        assert _gate_receipt_count(path) == 0
        assert _successful_receipt_count(path) == 0

        journal.clear()
        with pytest.raises(AconsoleError) as agent:
            _ = await recover.recover(
                _Principal(_PROJECT, ActorRole.AGENT),
                _AN1,
                _COMMIT,
                _REPORT,
            )
        assert agent.value.code is ErrorCode.ROLE_FORBIDDEN
        assert agent.value.details["check"] == "actor"
        assert journal == []
        assert _node_row(path, _AN1) == before
        assert _attempt_rows(path, _AN1) == attempts_before

        with pytest.raises(AconsoleError) as foreign:
            _ = await recover.recover(
                _Principal(_OTHER_PROJECT, ActorRole.HUMAN),
                _AN1,
                _COMMIT,
                _REPORT,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"
        assert journal == []
        assert _node_row(path, _AN1) == before

        for invalid_oid in ("A" * 40, "a" * 39, "z" * 40):
            with pytest.raises(AconsoleError) as oid:
                _ = await recover.recover(_human(), _AN1, invalid_oid, _REPORT)
            assert oid.value.code is ErrorCode.INVALID_PARAMS
            assert oid.value.details["check"] == "commit_oid"
            assert journal == []
            assert _node_row(path, _AN1) == before

        for report_ref in ("", "   "):
            with pytest.raises(AconsoleError) as report:
                _ = await recover.recover(_human(), _AN1, _COMMIT, report_ref)
            assert report.value.code is ErrorCode.INVALID_PARAMS
            assert report.value.details["check"] == "report_ref"
            assert journal == []
            assert _node_row(path, _AN1) == before

        receipt = await recover.recover(_human(), _AN1, _COMMIT, _REPORT)
        assert receipt.status is NodeStatus.ACCEPTED
        assert receipt.node_id == _AN1
        assert receipt.plan_id == _PLAN
        assert receipt.node_key == "AN-1"
        assert receipt.commit_oid == _COMMIT
        assert receipt.report_ref == _REPORT
        assert receipt.attempts_used == 4
        assert receipt.max_attempts == 4
        assert receipt.created
        assert not receipt.replayed
        assert receipt.audit_count == 1

        plan = await _load(writer, _PLAN)
        node = plan.nodes_by_key["AN-1"]
        assert node.status is NodeStatus.ACCEPTED
        assert node.accepted_commit_oid == _COMMIT
        assert node.accepted_report_ref == _REPORT
        assert node.attempts_used == 4
        assert plan.nodes_by_key["AN-2"].status is NodeStatus.PENDING
        assert plan.edges == (PlanEdge(_AN1, _AN2),)
        assert _attempt_rows(path, _AN1) == attempts_before
        assert _gate_receipt_count(path) == 0
        assert _successful_receipt_count(path) == 0
        assert _audit_count(path) == 1
        outcome = _audit_outcome(path)
        assert _COMMIT in outcome
        assert _REPORT in outcome
        accepted_version = node.version

        replay = await recover.recover(_human(), _AN1, _COMMIT, _REPORT)
        assert replay.replayed
        assert not replay.created
        assert replay.audit_count == 0
        assert _same_receipt(replay, receipt)
        assert _node_row(path, _AN1)[4] == accepted_version
        assert _audit_count(path) == 1
        assert _gate_receipt_count(path) == 0

        with pytest.raises(AconsoleError) as changed:
            _ = await recover.recover(_human(), _AN1, _OTHER_COMMIT, _REPORT)
        assert changed.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert changed.value.details["check"] == "accepted_evidence"
        assert _node_row(path, _AN1)[4] == accepted_version
        assert _audit_count(path) == 1
        assert _attempt_rows(path, _AN1) == attempts_before
    finally:
        await writer.aclose()

    restarted = _writer(path)
    repository = AttemptRepository()
    try:
        plan = await _load(restarted, _PLAN)
        node = plan.nodes_by_key["AN-1"]
        assert node.status is NodeStatus.ACCEPTED
        assert node.accepted_commit_oid == _COMMIT
        assert node.accepted_report_ref == _REPORT
        assert node.attempts_used == 4
        assert plan.nodes_by_key["AN-2"].status is NodeStatus.PENDING
        assert plan.edges == (PlanEdge(_AN1, _AN2),)

        history: list[AttemptStatus] = []
        numbers: list[int] = []
        for attempt_id in _ATTEMPTS:
            attempt = await repository.read_async(restarted, attempt_id)
            assert attempt is not None
            history.append(attempt.status)
            numbers.append(attempt.attempt_no)
        assert history == [AttemptStatus.FAILED] * 4
        assert numbers == [1, 2, 3, 4]
        assert _gate_receipt_count(path) == 0
        assert _successful_receipt_count(path) == 0
        assert _attempt_rows(path, _AN1) == attempts_before

        recovered = RecoverNode(SqlitePlanUnitOfWork(_PROJECT, restarted))
        replay = await recovered.recover(_human(), _AN1, _COMMIT, _REPORT)
        assert replay.replayed
        assert not replay.created
        assert _same_receipt(replay, receipt)
        assert _audit_count(path) == 1
    finally:
        await restarted.aclose()


@pytest.mark.thread_unsafe
def test_non_exhausted_or_non_terminal_nodes_are_refused(tmp_path: Path) -> None:
    asyncio.run(_refuse_ineligible_nodes(tmp_path))


async def _refuse_ineligible_nodes(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    recover = RecoverNode(SqlitePlanUnitOfWork(_PROJECT, writer))
    try:
        await writer.submit(lambda connection: save_plan(connection, _boundary_plan()))
        await writer.submit(
            lambda connection: _seed_attempt(
                connection,
                _BUDGET_NODE,
                "att_h06_budget_1",
                1,
                AttemptStatus.FAILED,
            )
        )
        await writer.submit(lambda connection: _seed_attempts(connection, _AN1, _ATTEMPTS))
        snapshots = {
            node_id: _node_row(path, node_id)
            for node_id in (_AN1, _BUDGET_NODE, _DONE_NODE, _PENDING_NODE)
        }

        refusals = (
            (_BUDGET_NODE, ErrorCode.NODE_TRANSITION_INVALID, "attempts"),
            (_DONE_NODE, ErrorCode.NODE_TRANSITION_INVALID, "status"),
            (_PENDING_NODE, ErrorCode.NODE_TRANSITION_INVALID, "status"),
            (_MISSING_NODE, ErrorCode.INVALID_PARAMS, "node_scope"),
        )
        for node_id, code, check in refusals:
            with pytest.raises(AconsoleError) as refused:
                _ = await recover.recover(_human(), node_id, _COMMIT, _REPORT)
            assert refused.value.code is code
            assert refused.value.details["check"] == check
            assert _audit_count(path) == 0
            for stored_id, snapshot in snapshots.items():
                assert _node_row(path, stored_id) == snapshot

        with pytest.raises(AconsoleError) as agent:
            _ = await recover.recover(
                _Principal(_PROJECT, ActorRole.AGENT),
                _AN1,
                _COMMIT,
                _REPORT,
            )
        assert agent.value.code is ErrorCode.ROLE_FORBIDDEN
        assert _audit_count(path) == 0

        accepted = await recover.recover(_human(), _AN1, _COMMIT, _REPORT)
        assert accepted.status is NodeStatus.ACCEPTED
        assert accepted.commit_oid == _COMMIT
        assert accepted.attempts_used == 4
        assert accepted.created
        assert _audit_count(path) == 1
        assert _gate_receipt_count(path) == 0
        assert _successful_receipt_count(path) == 0
        assert snapshots[_BUDGET_NODE] == _node_row(path, _BUDGET_NODE)
        assert snapshots[_DONE_NODE] == _node_row(path, _DONE_NODE)
        assert snapshots[_PENDING_NODE] == _node_row(path, _PENDING_NODE)
    finally:
        await writer.aclose()

    reopened = _load_sync(path, _BOUNDARY_PLAN)
    node = reopened.nodes_by_key["AN-1"]
    assert node.status is NodeStatus.ACCEPTED
    assert node.accepted_commit_oid == _COMMIT
    assert node.accepted_report_ref == _REPORT
    assert _attempt_rows(path, _AN1) == (
        ("att_h06_an1_1", 1, "failed"),
        ("att_h06_an1_2", 2, "failed"),
        ("att_h06_an1_3", 3, "failed"),
        ("att_h06_an1_4", 4, "failed"),
    )
    assert _audit_count(path) == 1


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


def _seed_attempts(
    connection: sqlite3.Connection,
    node_id: str,
    attempt_ids: tuple[str, ...],
) -> None:
    for attempt_no, attempt_id in enumerate(attempt_ids, start=1):
        _seed_attempt(
            connection,
            node_id,
            attempt_id,
            attempt_no,
            AttemptStatus.FAILED,
        )


def _seed_attempt(
    connection: sqlite3.Connection,
    node_id: str,
    attempt_id: str,
    attempt_no: int,
    status: AttemptStatus,
) -> None:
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
            _COMMIT,
            _CONTRACT,
            status.value,
            "fixture_failure",
            _NOW_MS,
            _NOW_MS + attempt_no,
        ),
    ).close()


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H06 accepted recovery",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=2,
        ),
        nodes=(
            _node(_PLAN, _AN1, "AN-1", NodeStatus.BLOCKED, attempts_used=4),
            _node(_PLAN, _AN2, "AN-2", NodeStatus.PENDING),
        ),
        edges=(PlanEdge(_AN1, _AN2),),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _boundary_plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _BOUNDARY_PLAN,
            "H06 recovery boundaries",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=4,
        ),
        nodes=(
            _node(_BOUNDARY_PLAN, _AN1, "AN-1", NodeStatus.BLOCKED, attempts_used=4),
            _node(
                _BOUNDARY_PLAN,
                _BUDGET_NODE,
                "BUDGET",
                NodeStatus.FAILED,
                attempts_used=3,
            ),
            _node(_BOUNDARY_PLAN, _DONE_NODE, "DONE", NodeStatus.DONE, attempts_used=4),
            _node(
                _BOUNDARY_PLAN,
                _PENDING_NODE,
                "PENDING",
                NodeStatus.PENDING,
                attempts_used=4,
            ),
        ),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node(
    plan_id: str,
    node_id: str,
    node_key: str,
    status: NodeStatus,
    *,
    attempts_used: int = 0,
) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=plan_id,
        node_key=node_key,
        level=1,
        paths=(f"src/{node_id}.py",),
        status=status,
        max_attempts=4,
        attempts_used=attempts_used,
        title=node_key,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _same_receipt(left: RecoveryReceipt, right: RecoveryReceipt) -> bool:
    fields = (
        "node_id",
        "plan_id",
        "node_key",
        "status",
        "commit_oid",
        "report_ref",
        "attempts_used",
        "max_attempts",
        "version",
        "accepted_at_epoch_ms",
    )
    return all(getattr(left, field) == getattr(right, field) for field in fields)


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


def _count(path: Path, sql: str) -> int:
    row = _one(path, sql, ())
    value = row[0]
    if not isinstance(value, int):
        raise AssertionError("expected an integer count")
    return value


def _gate_receipt_count(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM gate_receipts")


def _successful_receipt_count(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM gate_receipts WHERE passed = 1")


def _audit_count(path: Path) -> int:
    return _count(
        path,
        "SELECT COUNT(*) FROM operation_replays WHERE operation = 'node.accept_commit'",
    )


def _audit_outcome(path: Path) -> str:
    row = _one(
        path,
        "SELECT outcome_json FROM operation_replays WHERE operation = 'node.accept_commit'",
        (),
    )
    value = row[0]
    if not isinstance(value, str):
        raise AssertionError("expected one audit outcome")
    return value


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _open_state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _writer(
    path: Path,
    journal: list[WriterEvent] | None = None,
) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer, journal=journal)
    writer.start()
    return writer
