"""H25: attach a gate verdict only to the live attempt and fence.

The real state database, the published writer, and the D18 plan repository are
used. A node is in progress on its second attempt while the first attempt is
already failed. Two successful gate jobs and receipts exist: one for the old
attempt/fence and one for the current claim.

Applying the current receipt closes the current attempt as passed and moves the
node to done, storing the OID actually verified by I15. A late receipt from the
old fence is refused without touching the node, the attempts, the jobs, or the
replay history. Repeating the current receipt returns its first result without
a second transition.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.apply_gate_verdict import apply_verdict
from application.use_cases.enqueue_gate_blast import GateCacheKey, GateReceipt
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import AttemptStatus, NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h25"
_OTHER_PROJECT = "prj_h25_other"
_PLAN = "pln_h25"
_NODE = "nod_h25"
_OLD_ATTEMPT = "att_h25_old"
_CURRENT_ATTEMPT = "att_h25_current"
_OLD_RECEIPT = "rcp_h25_old"
_CURRENT_RECEIPT = "rcp_h25_current"
_FAILED_RECEIPT = "rcp_h25_failed"
_OLD_JOB = "job_h25_old"
_CURRENT_JOB = "job_h25_current"
_FAILED_JOB = "job_h25_failed"
_OLD_FENCE = 8
_CURRENT_FENCE = 9
_OLD_VERSION = 5
_OLD_OID = "a" * 40
_CURRENT_OID = "b" * 40
_OLD_HASH = "c" * 64
_CURRENT_HASH = "d" * 64
_CONTRACT = "e" * 64
_NOW_MS = 1_700_000_000_000
_LEASE = "lease_h25"
_TAB = "tab_h25"
_BOOT = "boot_h25"

_NODE_ROW = " ".join(
    (
        "SELECT status, fence, lease_expires_at_epoch_ms, attempts_used,",
        "max_attempts, version, updated_at_epoch_ms",
        "FROM plan_nodes WHERE node_id = ?",
    )
)
_ATTEMPT_ROWS = " ".join(
    (
        "SELECT attempt_id, attempt_no, status, ended_at_epoch_ms,",
        "failure_reason, checkpoint_oid",
        "FROM node_attempts WHERE node_id = ? ORDER BY attempt_no",
    )
)
_JOB_ROWS = "SELECT job_id, status, result_json FROM async_jobs ORDER BY job_id"
_RECEIPT_ROWS = " ".join(
    (
        "SELECT receipt_id, attempt_id, tier, verified_commit_oid,",
        "state_hash, passed FROM gate_receipts ORDER BY receipt_id",
    )
)
_REPLAY_COUNT = "SELECT COUNT(*) FROM operation_replays"


def _key(state_hash: str) -> GateCacheKey:
    return GateCacheKey(
        state_hash=state_hash,
        profile_digest="profile_h25",
        tool_versions=(("pytest", "8.3.0"),),
    )


def _receipt(
    job_id: str,
    receipt_id: str,
    state_hash: str,
    verified_oid: str,
    *,
    project_id: str = _PROJECT,
    requested_oid: str | None = None,
) -> GateReceipt:
    return GateReceipt(
        receipt_id=receipt_id,
        job_id=job_id,
        project_id=project_id,
        key=_key(state_hash),
        requested_oid=verified_oid if requested_oid is None else requested_oid,
        verified_oid=verified_oid,
        exit_code=0,
        log="h25 fixture receipt",
    )


def _current_receipt() -> GateReceipt:
    return _receipt(_CURRENT_JOB, _CURRENT_RECEIPT, _CURRENT_HASH, _CURRENT_OID)


def _old_receipt() -> GateReceipt:
    return _receipt(_OLD_JOB, _OLD_RECEIPT, _OLD_HASH, _OLD_OID)


@pytest.mark.thread_unsafe
def test_current_verdict_wins_and_stale_fence_is_refused(tmp_path: Path) -> None:
    asyncio.run(_verdict_lifecycle(tmp_path))


async def _verdict_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(_seed_attempts)
        await writer.submit(_seed_jobs)
        await writer.submit(_seed_receipts)

        before_node = _node_row(path)
        before_attempts = _attempt_rows(path)
        before_jobs = _job_rows(path)
        before_receipts = _receipt_rows(path)
        assert before_node[0] == NodeStatus.IN_PROGRESS.value
        assert before_node[1] == _CURRENT_FENCE
        assert before_node[3] == 2
        assert before_node[5] == _OLD_VERSION
        assert [row[2] for row in before_attempts] == ["failed", "running"]
        assert len(before_jobs) == 3
        assert len(before_receipts) == 2
        assert _count(path, _REPLAY_COUNT) == 0

        applied = await apply_verdict(
            _CURRENT_JOB,
            _NODE,
            _CURRENT_ATTEMPT,
            _CURRENT_FENCE,
            _current_receipt(),
            uow=uow,
        )
        assert applied.job_id == _CURRENT_JOB
        assert applied.receipt_id == _CURRENT_RECEIPT
        assert applied.node_id == _NODE
        assert applied.attempt_id == _CURRENT_ATTEMPT
        assert applied.fence == _CURRENT_FENCE
        assert applied.previous_status is NodeStatus.IN_PROGRESS
        assert applied.status is NodeStatus.DONE
        assert applied.node_status is NodeStatus.DONE
        assert applied.status_text == "done"
        assert applied.previous_attempt_status is AttemptStatus.RUNNING
        assert applied.attempt_status is AttemptStatus.PASSED
        assert applied.attempt_status_text == "passed"
        assert applied.passed is True
        assert applied.receipt_passed is True
        assert applied.verified_oid == _CURRENT_OID
        assert applied.accepted_commit_oid == _CURRENT_OID
        assert applied.state_hash == _CURRENT_HASH
        assert applied.version == _OLD_VERSION + 1
        assert applied.applied is True
        assert applied.changed is True
        assert applied.replayed is False

        committed_node = _node_row(path)
        committed_attempts = _attempt_rows(path)
        committed_jobs = _job_rows(path)
        assert committed_node[0] == NodeStatus.DONE.value
        assert committed_node[1] == _CURRENT_FENCE
        assert committed_node[2] == 0
        assert committed_node[3] == 2
        assert committed_node[4] == 4
        assert committed_node[5] == _OLD_VERSION + 1
        assert committed_attempts[0] == before_attempts[0]
        current = committed_attempts[1]
        assert current[0] == _CURRENT_ATTEMPT
        assert current[2] == AttemptStatus.PASSED.value
        assert current[3] == applied.updated_at_epoch_ms
        assert current[4] is None
        assert current[5] == _CURRENT_OID
        assert committed_jobs == before_jobs
        assert _receipt_rows(path) == before_receipts
        assert _count(path, _REPLAY_COUNT) == 1

        replayed = await apply_verdict(
            _CURRENT_JOB,
            _NODE,
            _CURRENT_ATTEMPT,
            _CURRENT_FENCE,
            _current_receipt(),
            uow=uow,
        )
        assert replayed.replayed is True
        assert replayed.applied is False
        assert replayed.changed is False
        assert replayed.status is NodeStatus.DONE
        assert replayed.attempt_status is AttemptStatus.PASSED
        assert replayed.version == applied.version
        assert _node_row(path) == committed_node
        assert _attempt_rows(path) == committed_attempts
        assert _job_rows(path) == before_jobs
        assert _count(path, _REPLAY_COUNT) == 1

        with pytest.raises(AconsoleError) as stale:
            _ = await apply_verdict(
                _OLD_JOB,
                _NODE,
                _OLD_ATTEMPT,
                _OLD_FENCE,
                _old_receipt(),
                uow=uow,
            )
        assert stale.value.code is ErrorCode.LEASE_STALE_FENCE
        assert stale.value.details["check"] == "fence"
        assert stale.value.details["expected"] == _CURRENT_FENCE
        assert stale.value.details["received"] == _OLD_FENCE
        assert _node_row(path) == committed_node
        assert _attempt_rows(path) == committed_attempts
        assert _job_rows(path) == before_jobs
        assert _count(path, _REPLAY_COUNT) == 1
    finally:
        await writer.aclose()

    restarted = _writer(path)
    try:
        after_restart = await apply_verdict(
            _CURRENT_JOB,
            _NODE,
            _CURRENT_ATTEMPT,
            _CURRENT_FENCE,
            _current_receipt(),
            uow=SqlitePlanUnitOfWork(_PROJECT, restarted),
        )
        assert after_restart.replayed is True
        assert after_restart.changed is False
        assert after_restart.version == applied.version
        assert _node_row(path) == committed_node
        assert _attempt_rows(path) == committed_attempts
        assert _count(path, _REPLAY_COUNT) == 1
    finally:
        await restarted.aclose()


@pytest.mark.thread_unsafe
def test_mismatched_tree_and_foreign_job_do_not_change_rows(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        await writer.submit(lambda connection: save_plan(connection, _plan()))
        await writer.submit(_seed_attempts)
        await writer.submit(_seed_jobs)
        await writer.submit(_seed_receipts)
        before_node = _node_row(path)
        before_attempts = _attempt_rows(path)
        before_jobs = _job_rows(path)
        before_receipts = _receipt_rows(path)

        wrong_tree = _receipt(_CURRENT_JOB, _CURRENT_RECEIPT, "f" * 64, _CURRENT_OID)
        with pytest.raises(AconsoleError) as tree:
            _ = await apply_verdict(
                _CURRENT_JOB,
                _NODE,
                _CURRENT_ATTEMPT,
                _CURRENT_FENCE,
                wrong_tree,
                uow=uow,
            )
        assert tree.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert tree.value.details["check"] == "state_hash"
        assert _node_row(path) == before_node
        assert _attempt_rows(path) == before_attempts
        assert _count(path, _REPLAY_COUNT) == 0

        with pytest.raises(AconsoleError) as missing_job:
            _ = await apply_verdict(
                "job_h25_missing",
                _NODE,
                _CURRENT_ATTEMPT,
                _CURRENT_FENCE,
                _current_receipt(),
                uow=uow,
            )
        assert missing_job.value.code is ErrorCode.INVALID_PARAMS
        assert missing_job.value.details["check"] == "job_scope"

        failed_receipt = _receipt(
            _FAILED_JOB,
            _FAILED_RECEIPT,
            _CURRENT_HASH,
            _CURRENT_OID,
        )
        with pytest.raises(AconsoleError) as failed_job:
            _ = await apply_verdict(
                _FAILED_JOB,
                _NODE,
                _CURRENT_ATTEMPT,
                _CURRENT_FENCE,
                failed_receipt,
                uow=uow,
            )
        assert failed_job.value.code is ErrorCode.GATE_VERIFICATION_FAILED
        assert failed_job.value.details["check"] == "job_status"

        with pytest.raises(AconsoleError) as old_attempt:
            _ = await apply_verdict(
                _CURRENT_JOB,
                _NODE,
                _OLD_ATTEMPT,
                _CURRENT_FENCE,
                _current_receipt(),
                uow=uow,
            )
        assert old_attempt.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert old_attempt.value.details["check"] == "current_attempt"

        with pytest.raises(AconsoleError) as wrong_fence:
            _ = await apply_verdict(
                _CURRENT_JOB,
                _NODE,
                _CURRENT_ATTEMPT,
                _OLD_FENCE,
                _current_receipt(),
                uow=uow,
            )
        assert wrong_fence.value.code is ErrorCode.LEASE_STALE_FENCE
        assert wrong_fence.value.details["check"] == "fence"

        with pytest.raises(AconsoleError) as foreign:
            _ = await apply_verdict(
                _CURRENT_JOB,
                _NODE,
                _CURRENT_ATTEMPT,
                _CURRENT_FENCE,
                _receipt(
                    _CURRENT_JOB,
                    _CURRENT_RECEIPT,
                    _CURRENT_HASH,
                    _CURRENT_OID,
                    project_id=_OTHER_PROJECT,
                ),
                uow=uow,
            )
        assert foreign.value.code is ErrorCode.INVALID_PARAMS
        assert foreign.value.details["check"] == "receipt_scope"

        assert _node_row(path) == before_node
        assert _attempt_rows(path) == before_attempts
        assert _job_rows(path) == before_jobs
        assert _receipt_rows(path) == before_receipts
        assert _count(path, _REPLAY_COUNT) == 0

        applied = await apply_verdict(
            _CURRENT_JOB,
            _NODE,
            _CURRENT_ATTEMPT,
            _CURRENT_FENCE,
            _current_receipt(),
            uow=uow,
        )
        assert applied.status is NodeStatus.DONE
        assert applied.attempt_status is AttemptStatus.PASSED
        assert _count(path, _REPLAY_COUNT) == 1
    finally:
        await writer.aclose()


def _seed_attempts(connection: sqlite3.Connection) -> None:
    _seed_attempt(connection, _OLD_ATTEMPT, 1, AttemptStatus.FAILED)
    _seed_attempt(connection, _CURRENT_ATTEMPT, 2, AttemptStatus.RUNNING)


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
            _NODE,
            attempt_no,
            _OLD_OID,
            _CONTRACT,
            status.value,
            None if status is AttemptStatus.RUNNING else "fixture_gate",
            _NOW_MS,
            ended,
        ),
    ).close()


def _seed_jobs(connection: sqlite3.Connection) -> None:
    _seed_job(
        connection,
        _OLD_JOB,
        "succeeded",
        _job_result("passed", _OLD_HASH, _OLD_OID, _OLD_RECEIPT),
    )
    _seed_job(
        connection,
        _CURRENT_JOB,
        "succeeded",
        _job_result("passed", _CURRENT_HASH, _CURRENT_OID, _CURRENT_RECEIPT),
    )
    _seed_job(
        connection,
        _FAILED_JOB,
        "failed",
        _job_result("failed", _CURRENT_HASH, _CURRENT_OID, _FAILED_RECEIPT),
    )


def _job_result(
    verdict: str,
    state_hash: str,
    verified_oid: str,
    receipt_id: str,
) -> str:
    payload: dict[str, JsonValue] = {
        "verdict": verdict,
        "state_hash": state_hash,
        "verified_oid": verified_oid,
        "requested_oid": verified_oid,
        "receipt_id": receipt_id,
    }
    return JsonSerializer.dumps(payload)


def _seed_job(
    connection: sqlite3.Connection,
    job_id: str,
    status: str,
    result_json: str,
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO async_jobs (",
                "job_id, kind, ref_id, status, progress_pct, stage_label,",
                "result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms)",
                "VALUES (?, 'gate_blast', ?, ?, 100, 'finished', ?, NULL, ?, ?)",
            ),
        ),
        (job_id, _NODE, status, result_json, _NOW_MS, _NOW_MS),
    ).close()


def _seed_receipts(connection: sqlite3.Connection) -> None:
    _seed_receipt(connection, _OLD_RECEIPT, _OLD_ATTEMPT, _OLD_HASH, _OLD_OID)
    _seed_receipt(
        connection,
        _CURRENT_RECEIPT,
        _CURRENT_ATTEMPT,
        _CURRENT_HASH,
        _CURRENT_OID,
    )


def _seed_receipt(
    connection: sqlite3.Connection,
    receipt_id: str,
    attempt_id: str,
    state_hash: str,
    verified_oid: str,
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO gate_receipts (",
                "receipt_id, attempt_id, tier, verified_commit_oid,",
                "state_hash, passed, output_log, created_at_epoch_ms)",
                "VALUES (?, ?, 2, ?, ?, 1, 'h25 fixture receipt', ?)",
            ),
        ),
        (receipt_id, attempt_id, verified_oid, state_hash, _NOW_MS),
    ).close()


def _plan() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(
            _PLAN,
            "H25 gate verdict",
            phase=TopologyPhase.FROZEN,
            baseline_nodes=1,
            contract_sha256=_CONTRACT,
        ),
        nodes=(
            PlanNode(
                node_id=_NODE,
                plan_id=_PLAN,
                node_key="N",
                level=1,
                paths=("src/h25.py",),
                status=NodeStatus.IN_PROGRESS,
                max_attempts=4,
                attempts_used=2,
                fence=_CURRENT_FENCE,
                lease_id=_LEASE,
                lease_tab_id=_TAB,
                lease_boot_id=_BOOT,
                lease_expires_at=_NOW_MS / 1000.0 + 600.0,
                version=_OLD_VERSION,
                title="N",
                created_at_epoch_ms=_NOW_MS,
                updated_at_epoch_ms=_NOW_MS,
            ),
        ),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _node_row(path: Path) -> tuple[object, ...]:
    return _one(path, _NODE_ROW, (_NODE,))


def _attempt_rows(path: Path) -> tuple[tuple[object, ...], ...]:
    return _rows(path, _ATTEMPT_ROWS, (_NODE,))


def _job_rows(path: Path) -> tuple[tuple[object, ...], ...]:
    return _rows(path, _JOB_ROWS, ())


def _receipt_rows(path: Path) -> tuple[tuple[object, ...], ...]:
    return _rows(path, _RECEIPT_ROWS, ())


def _count(path: Path, sql: str) -> int:
    row = _one(path, sql, ())
    value = row[0]
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssertionError("expected an integer count")
    return value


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


def _writer(path: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()
    return writer
