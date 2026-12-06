"""H22: hand one blocked attempt to the operator exactly once.

The real state database, the published writers, D20 attempts, and H06 recovery
are used throughout. Two identical signals from one attempt return one stable
inbox id and leave exactly one ``plan_inbox`` row, including when two writers
compete. Neither the node nor its attempt changes, so the operator can still
accept the commit through H06 after the escalation. A foreign project, a
foreign node/attempt scope, and malformed values are refused before any row is
written.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.escalate_node import EscalateNode, EscalationReason
from application.use_cases.recover_node import RecoverNode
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
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h22"
_OTHER_PROJECT = "prj_h22_other"
_PLAN = "pln_h22"
_NODE = "nod_h22"
_OTHER_NODE = "nod_h22_other"
_ATTEMPT = "att_h22_4"
_OTHER_ATTEMPT = "att_h22_other_1"
_MISSING = "nod_h22_missing"
_ATTEMPTS = tuple(f"att_h22_{number}" for number in range(1, 5))
_COMMIT = "c" * 40
_REPORT = "report://g6/h22"
_CONTRACT = "2" * 64
_BASE_OID = "b" * 40
_NOW_MS = 1_700_000_000_000

_INBOX_ROW = " ".join(
    (
        "SELECT inbox_id, plan_id, node_id, kind, message, resolved",
        "FROM plan_inbox",
    )
)
_NODE_ROW = " ".join(
    (
        "SELECT status, attempts_used, version FROM plan_nodes",
        "WHERE node_id = ?",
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


def _human(project_id: str = _PROJECT) -> _Principal:
    return _Principal(project_id)


@pytest.mark.thread_unsafe
def test_identical_signals_write_one_inbox_row_and_keep_recovery(
    tmp_path: Path,
) -> None:
    asyncio.run(_duplicate_lifecycle(tmp_path))


async def _duplicate_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        await _seed(writer)
        before = (_node_row(path, _NODE), _attempt_rows(path, _NODE))
        first, second = await asyncio.gather(
            EscalateNode(uow).escalate(
                _human(),
                _NODE,
                _ATTEMPT,
                EscalationReason.ATTEMPTS_EXHAUSTED,
            ),
            EscalateNode(uow).escalate(
                _human(),
                _NODE,
                _ATTEMPT,
                EscalationReason.ATTEMPTS_EXHAUSTED,
            ),
        )

        assert first.inbox_id == second.inbox_id
        assert first.id == first.inbox_id
        assert first.plan_id == second.plan_id == _PLAN
        assert first.node_id == second.node_id == _NODE
        assert first.attempt_id == second.attempt_id == _ATTEMPT
        assert first.kind == second.kind == "attempts_exhausted"
        assert first.reason is EscalationReason.ATTEMPTS_EXHAUSTED
        assert first.reason == "attempts_exhausted"
        assert first.message == second.message == "attempts_exhausted"
        assert first.node_status is NodeStatus.BLOCKED
        assert first.status is NodeStatus.BLOCKED
        assert first.attempt_status is AttemptStatus.FAILED
        assert not first.resolved
        assert {first.created, second.created} == {True, False}
        assert _inbox_count(path) == 1

        replay = await EscalateNode(uow).escalate(
            _human(),
            _NODE,
            _ATTEMPT,
            "ATTEMPTS_EXHAUSTED",
        )
        assert replay.inbox_id == first.inbox_id
        assert replay.replayed
        assert replay.deduplicated
        assert not replay.created
        assert replay == first
        assert _inbox_count(path) == 1
        assert _inbox_row(path) == (
            first.inbox_id,
            _PLAN,
            _NODE,
            "attempts_exhausted",
            "attempts_exhausted",
            0,
        )
        assert (_node_row(path, _NODE), _attempt_rows(path, _NODE)) == before

        receipt = await RecoverNode(uow).recover(
            _human(),
            _NODE,
            _COMMIT,
            _REPORT,
        )
        assert receipt.status is NodeStatus.ACCEPTED
        assert receipt.attempts_used == 4
        assert _node_row(path, _NODE)[0] == "accepted"
        assert _inbox_count(path) == 1
        assert _inbox_row(path)[0] == first.inbox_id
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_two_competing_writers_share_one_inbox_id(tmp_path: Path) -> None:
    asyncio.run(_competing_writers(tmp_path))


async def _competing_writers(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    setup = _writer(path)
    try:
        await _seed(setup)
    finally:
        await setup.aclose()

    left = _writer(path)
    right = _writer(path)
    try:
        first, second = await asyncio.gather(
            EscalateNode(SqlitePlanUnitOfWork(_PROJECT, left)).escalate(
                _human(),
                _NODE,
                _ATTEMPT,
                EscalationReason.ATTEMPTS_EXHAUSTED,
            ),
            EscalateNode(SqlitePlanUnitOfWork(_PROJECT, right)).escalate(
                _human(),
                _NODE,
                _ATTEMPT,
                EscalationReason.ATTEMPTS_EXHAUSTED,
            ),
        )
        assert first.inbox_id == second.inbox_id
        assert {first.created, second.created} == {True, False}
        assert _inbox_count(path) == 1
        assert _inbox_row(path)[0] == first.inbox_id
        assert _node_row(path, _NODE)[0] == "blocked"
    finally:
        await left.aclose()
        await right.aclose()


@pytest.mark.thread_unsafe
def test_foreign_scope_and_malformed_requests_write_nothing(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    escalate = EscalateNode(uow)
    try:
        await _seed(writer)
        before = (_node_row(path, _NODE), _attempt_rows(path, _NODE))

        with pytest.raises(AconsoleError) as principal:
            _ = await escalate.escalate(
                _human(_OTHER_PROJECT),
                _NODE,
                _ATTEMPT,
                EscalationReason.ATTEMPTS_EXHAUSTED,
            )
        assert principal.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert principal.value.details["check"] == "project"

        foreign = EscalateNode(SqlitePlanUnitOfWork(_OTHER_PROJECT, writer))
        with pytest.raises(AconsoleError) as project:
            _ = await foreign.escalate(
                _human(_OTHER_PROJECT),
                _NODE,
                _ATTEMPT,
                EscalationReason.ATTEMPTS_EXHAUSTED,
            )
        assert project.value.code is ErrorCode.INVALID_PARAMS
        assert project.value.details["check"] == "node_scope"

        refusals = (
            (_MISSING, _ATTEMPT, "node_scope"),
            (_NODE, "att_h22_missing", "attempt_id"),
            (_NODE, _OTHER_ATTEMPT, "attempt_scope"),
        )
        for node_id, attempt_id, check in refusals:
            with pytest.raises(AconsoleError) as refused:
                _ = await escalate.escalate(
                    _human(),
                    node_id,
                    attempt_id,
                    EscalationReason.ATTEMPTS_EXHAUSTED,
                )
            assert refused.value.code is ErrorCode.INVALID_PARAMS
            assert refused.value.details["check"] == check

        for bad_node in ("", "bad\x00node"):
            with pytest.raises(AconsoleError) as node:
                _ = await escalate.escalate(
                    _human(),
                    bad_node,
                    _ATTEMPT,
                    EscalationReason.ATTEMPTS_EXHAUSTED,
                )
            assert node.value.code is ErrorCode.INVALID_PARAMS
            assert node.value.details["check"] == "node_id"

        for bad_attempt in ("", "bad\x00attempt"):
            with pytest.raises(AconsoleError) as attempt:
                _ = await escalate.escalate(
                    _human(),
                    _NODE,
                    bad_attempt,
                    EscalationReason.ATTEMPTS_EXHAUSTED,
                )
            assert attempt.value.code is ErrorCode.INVALID_PARAMS
            assert attempt.value.details["check"] == "attempt_id"

        for bad_reason in ("", "bad\x00reason", None):
            with pytest.raises(AconsoleError) as reason:
                _ = await escalate.escalate(
                    _human(),
                    _NODE,
                    _ATTEMPT,
                    bad_reason,  # pyright: ignore[reportArgumentType]
                )
            assert reason.value.code is ErrorCode.INVALID_PARAMS
            assert reason.value.details["check"] == "reason"

        assert _inbox_count(path) == 0
        assert (_node_row(path, _NODE), _attempt_rows(path, _NODE)) == before

        created = await escalate.escalate(
            _human(),
            _NODE,
            _ATTEMPT,
            EscalationReason.SCOPE_REQUEST,
        )
        assert created.kind == "scope_request"
        assert created.message == "scope_request"
        assert _inbox_count(path) == 1
        assert (_node_row(path, _NODE), _attempt_rows(path, _NODE)) == before
    finally:
        await writer.aclose()


async def _seed(writer: SqliteWriterThread) -> None:
    await writer.submit(lambda connection: save_plan(connection, _plan()))
    await writer.submit(lambda connection: _seed_attempts(connection))


def _seed_attempts(connection: sqlite3.Connection) -> None:
    for attempt_no, attempt_id in enumerate(_ATTEMPTS, start=1):
        _insert_attempt(connection, _NODE, attempt_id, attempt_no)
    _insert_attempt(connection, _OTHER_NODE, _OTHER_ATTEMPT, 1)


def _insert_attempt(
    connection: sqlite3.Connection,
    node_id: str,
    attempt_id: str,
    attempt_no: int,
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
            _BASE_OID,
            _CONTRACT,
            AttemptStatus.FAILED.value,
            "fixture_failure",
            _NOW_MS,
            _NOW_MS + attempt_no,
        ),
    ).close()


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H22 escalation",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=2,
        ),
        nodes=(
            _node(_NODE, "H22"),
            _node(_OTHER_NODE, "H22-OTHER"),
        ),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node(node_id: str, node_key: str) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=node_key,
        level=1,
        paths=(f"src/{node_id}.py",),
        status=NodeStatus.BLOCKED,
        max_attempts=4,
        attempts_used=4,
        title=node_key,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _inbox_count(path: Path) -> int:
    row = _one(path, "SELECT COUNT(*) FROM plan_inbox", ())
    value = row[0]
    if not isinstance(value, int):
        raise AssertionError("plan_inbox count is not an integer")
    return value


def _inbox_row(path: Path) -> tuple[object, ...]:
    return _one(path, _INBOX_ROW, ())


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
            raise AssertionError("attempt row is not a tuple")
        rows.append(item)
    return tuple(rows)


def _one(
    path: Path,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...]:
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
