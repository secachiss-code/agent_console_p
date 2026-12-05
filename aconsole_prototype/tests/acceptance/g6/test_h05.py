"""H05: save one L2 block idempotently on the current live attempt.

The real state database, the published writer, the H01 freeze, and the H03
claim are used throughout. A fake clock gives the test a live and an expired
lease on the same stored row. The first submit appends spec with seq 1 and
stores its request digest. An identical submit returns that receipt without a
second block, a changed digest under the same request id is refused, and a
stale fence for a new request writes nothing. After a writer restart the old
request still replays while a new request continues at seq 2.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.claim_node import ClaimNode, LeaseReceipt
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.submit_node_step import SubmitNodeStep
from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.node_attempt import NodeAttempt
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, L2StepCursor, NodeStatus, TopologyPhase
from infrastructure.persistence.attempt_repository import read_attempt
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h05"
_OTHER_PROJECT = "prj_h05_other"
_PLAN = "pln_h05"
_NODE = "nod_h05"
_ATTEMPT = "att_h05"
_OTHER_ATTEMPT = "att_h05_other"
_TAB = "tab_h05"
_OTHER_TAB = "tab_h05_other"
_BOOT = "boot_h05"
_OTHER_BOOT = "boot_h05_other"
_LEASE = "lease_h05"
_BASE_OID = "a" * 40
_NOW_MS = 1_700_000_000_000

_REQUEST_SPEC = "req_h05_spec"
_REQUEST_PATCH = "req_h05_patch"
_REQUEST_VERIFY = "req_h05_verify"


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
def test_identical_replay_survives_restart_and_changed_digest_conflicts(
    tmp_path: Path,
) -> None:
    asyncio.run(_idempotent_lifecycle(tmp_path))


async def _idempotent_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    clock = _FakeClock(time.time())
    submit = SubmitNodeStep(uow, clock)
    body = StepSubmission(L2StepCursor.SPEC, "d" * 64)
    try:
        contract, claimed = await _claimed_node(writer, uow)
        clock.now = claimed.expires_at - 60.0
        await writer.submit(lambda connection: _seed_attempt(connection, contract))

        first = await submit.submit(_human(), _ATTEMPT, claimed.fence, _REQUEST_SPEC, body)
        assert first.seq == 1
        assert first.step is L2StepCursor.SPEC
        assert first.cursor is L2StepCursor.PATCH
        assert first.attempt_id == _ATTEMPT
        assert first.request_id == _REQUEST_SPEC
        assert not first.replayed
        assert first.created
        assert _block_count(path) == 1
        assert _replay_count(path) == 1

        replay = await submit.submit(_human(), _ATTEMPT, claimed.fence, _REQUEST_SPEC, body)
        assert replay.replayed
        assert not replay.created
        assert _same_receipt(replay, first)
        assert _block_count(path) == 1
        assert _replay_count(path) == 1

        changed = StepSubmission(L2StepCursor.SPEC, "e" * 64)
        with pytest.raises(AconsoleError) as conflict:
            _ = await submit.submit(_human(), _ATTEMPT, claimed.fence, _REQUEST_SPEC, changed)
        assert conflict.value.code is ErrorCode.INVALID_PARAMS
        assert conflict.value.details["check"] == "request_digest"
        assert _block_count(path) == 1
        assert _replay_count(path) == 1
        assert _cursor(path) is L2StepCursor.PATCH

        # A foreign project is refused before the writer is reached.
        with pytest.raises(AconsoleError) as foreign:
            _ = await submit.submit(
                _Principal(_OTHER_PROJECT, _TAB, _BOOT),
                _ATTEMPT,
                claimed.fence,
                _REQUEST_PATCH,
                StepSubmission(L2StepCursor.PATCH, "f" * 64),
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert _block_count(path) == 1
    finally:
        await writer.aclose()

    restarted = _writer(path)
    replay_use_case = SubmitNodeStep(SqlitePlanUnitOfWork(_PROJECT, restarted), clock)
    try:
        after_restart = await replay_use_case.submit(
            _human(),
            _ATTEMPT,
            claimed.fence,
            _REQUEST_SPEC,
            body,
        )
        assert after_restart.replayed
        assert _same_receipt(after_restart, first)
        assert _block_count(path) == 1
        assert _replay_count(path) == 1

        # Replay wins over a stale fence for the old request.
        old_with_stale_fence = await replay_use_case.submit(
            _human(),
            _ATTEMPT,
            claimed.fence - 1,
            _REQUEST_SPEC,
            body,
        )
        assert old_with_stale_fence.replayed
        assert old_with_stale_fence.seq == 1

        # A new request with a stale fence writes neither a block nor a replay.
        patch = StepSubmission(L2StepCursor.PATCH, "f" * 64)
        with pytest.raises(AconsoleError) as stale:
            _ = await replay_use_case.submit(
                _human(),
                _ATTEMPT,
                claimed.fence - 1,
                _REQUEST_PATCH,
                patch,
            )
        assert stale.value.code is ErrorCode.LEASE_STALE_FENCE
        assert _block_count(path) == 1
        assert _replay_count(path) == 1

        second = await replay_use_case.submit(
            _human(),
            _ATTEMPT,
            claimed.fence,
            _REQUEST_PATCH,
            patch,
        )
        assert not second.replayed
        assert second.seq == 2
        assert second.step is L2StepCursor.PATCH
        assert second.cursor is L2StepCursor.TEST
        assert _block_count(path) == 2
        assert _replay_count(path) == 2
    finally:
        await restarted.aclose()

    reopened = _read_attempt(path)
    assert [block.seq for block in reopened.blocks] == [1, 2]
    assert [block.step for block in reopened.blocks] == [
        L2StepCursor.SPEC,
        L2StepCursor.PATCH,
    ]
    assert reopened.get_cursor() is L2StepCursor.TEST


@pytest.mark.thread_unsafe
def test_refusals_leave_the_chain_unchanged(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    clock = _FakeClock(time.time())
    submit = SubmitNodeStep(uow, clock)
    try:
        contract, claimed = await _claimed_node(writer, uow)
        live_now = claimed.expires_at - 60.0
        clock.now = live_now
        await writer.submit(lambda connection: _seed_attempt(connection, contract))
        await writer.submit(
            lambda connection: _seed_attempt(
                connection,
                contract,
                attempt_id=_OTHER_ATTEMPT,
                attempt_no=2,
            ),
        )
        spec = StepSubmission(L2StepCursor.SPEC, "d" * 64)

        await _refused(
            submit,
            _human(_OTHER_TAB, _BOOT),
            _REQUEST_SPEC,
            claim=claimed,
            code=ErrorCode.LEASE_EXPIRED,
            check="owner",
            path=path,
        )
        await _refused(
            submit,
            _human(_TAB, _OTHER_BOOT),
            _REQUEST_SPEC,
            claim=claimed,
            code=ErrorCode.LEASE_EXPIRED,
            check="boot",
            path=path,
        )
        await _refused(
            submit,
            _human(),
            _REQUEST_SPEC,
            claim=claimed,
            fence=claimed.fence - 1,
            code=ErrorCode.LEASE_STALE_FENCE,
            check="fence",
            path=path,
        )
        with pytest.raises(AconsoleError) as attempt:
            _ = await submit.submit(
                _human(),
                _OTHER_ATTEMPT,
                claimed.fence,
                _REQUEST_SPEC,
                spec,
            )
        assert attempt.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert attempt.value.details["check"] == "current_attempt"
        assert _block_count(path) == 0

        clock.now = claimed.expires_at + 1.0
        await _refused(
            submit,
            _human(),
            _REQUEST_SPEC,
            claim=claimed,
            code=ErrorCode.LEASE_EXPIRED,
            check="expiry",
            path=path,
        )

        clock.now = live_now
        first = await submit.submit(_human(), _ATTEMPT, claimed.fence, _REQUEST_SPEC, spec)
        assert first.seq == 1
        with pytest.raises(AconsoleError) as order:
            _ = await submit.submit(
                _human(),
                _ATTEMPT,
                claimed.fence,
                _REQUEST_VERIFY,
                StepSubmission(L2StepCursor.VERIFY, "9" * 64),
            )
        assert order.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert _block_count(path) == 1
        assert _replay_count(path) == 1
        assert _cursor(path) is L2StepCursor.PATCH
    finally:
        await writer.aclose()


async def _refused(
    submit: SubmitNodeStep,
    principal: _Principal,
    request_id: str,
    *,
    claim: LeaseReceipt,
    code: ErrorCode,
    check: str,
    path: Path,
    fence: int | None = None,
) -> None:
    with pytest.raises(AconsoleError) as caught:
        _ = await submit.submit(
            principal,
            _ATTEMPT,
            claim.fence if fence is None else fence,
            request_id,
            StepSubmission(L2StepCursor.SPEC, "d" * 64),
        )
    assert caught.value.code is code
    assert caught.value.details["check"] == check
    assert _block_count(path) == 0
    assert _replay_count(path) == 0


async def _claimed_node(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
) -> tuple[str, LeaseReceipt]:
    await writer.submit(lambda connection: save_plan(connection, _draft()))
    frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), ())
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.contract_sha256 is not None
    claimed = await ClaimNode(uow).claim(_human(), _NODE, 0, _LEASE)
    assert claimed.status is NodeStatus.IN_PROGRESS
    assert claimed.fence == 1
    assert claimed.boot_id == _BOOT
    return frozen.contract_sha256, claimed


def _seed_attempt(
    connection: sqlite3.Connection,
    contract: str,
    *,
    attempt_id: str = _ATTEMPT,
    attempt_no: int = 1,
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO node_attempts (",
                "attempt_id, node_id, attempt_no, base_oid,",
                "contract_sha256, status, started_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, 'running', ?)",
            ),
        ),
        (attempt_id, _NODE, attempt_no, _BASE_OID, contract, _NOW_MS),
    ).close()


def _draft() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H05 L2"),
        nodes=(
            PlanNode(
                node_id=_NODE,
                plan_id=_PLAN,
                node_key="N",
                level=1,
                paths=("src/h05.py",),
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
    return (FreezeContractItem("N", 1, ("src/h05.py",)),)


def _same_receipt(left: object, right: object) -> bool:
    fields = (
        "attempt_id",
        "request_id",
        "seq",
        "step",
        "block_id",
        "block_hash",
        "receipt_hash",
        "cursor",
    )
    return all(getattr(left, field) == getattr(right, field) for field in fields)


def _block_count(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM node_step_blocks")


def _replay_count(path: Path) -> int:
    return _count(path, "SELECT COUNT(*) FROM operation_replays")


def _count(path: Path, sql: str) -> int:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute(sql)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw):
        raise AssertionError("expected one count row")
    value = raw[0]
    if not isinstance(value, int):
        raise AssertionError("expected an integer count")
    return value


def _cursor(path: Path) -> L2StepCursor | None:
    return _read_attempt(path).get_cursor()


def _read_attempt(path: Path) -> NodeAttempt:
    connection = open_project_reader(path)
    try:
        attempt = read_attempt(connection, _ATTEMPT)
    finally:
        connection.close()
    assert attempt is not None
    return attempt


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
