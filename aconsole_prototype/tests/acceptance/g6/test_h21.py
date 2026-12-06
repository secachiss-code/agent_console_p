"""H21: reset only the unfinished L2 step and keep committed evidence.

The real state database, H01 freeze, H03 claim, D20 attempt chain, I13 shaper,
H05 submit, and H20 begin are used throughout. One spec block is committed and
patch stays open. Reset revalidates patch and its live fence, returns the same
context, and leaves the stored block and its replay receipt untouched. A new
begin after the reset still returns patch with the same open-step key and next
sequence. Stale fences, a non-current attempt, a wrong cursor, and malformed
requests are refused without changing the committed chain.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from application.use_cases.begin_node_step import BeginNodeStep
from application.use_cases.begin_node_step_payload import open_step_digest
from application.use_cases.claim_node import ClaimNode, LeaseReceipt
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.reset_node_step import ResetNodeStep
from application.use_cases.submit_node_step import SubmitNodeStep
from application.use_cases.submit_node_step_dto import StepSubmission
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, L2StepCursor, NodeStatus
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h21"
_OTHER_PROJECT = "prj_h21_other"
_PLAN = "pln_h21"
_NODE = "nod_h21"
_ATTEMPT = "att_h21"
_STALE_ATTEMPT = "att_h21_other"
_TAB = "tab_h21"
_BOOT = "boot_h21"
_LEASE = "lease_h21"
_BASE_OID = "b" * 40
_NOW_MS = 1_700_000_000_000
_SPEC_REQUEST = "req_h21_spec"
_TARGET_SOURCE = '''"""H21 target module."""


def run() -> str:
    return "reset"
'''


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str = _TAB
    boot_id: str | None = _BOOT
    actor: ActorRole = ActorRole.HUMAN


def _human() -> _Principal:
    return _Principal(_PROJECT)


@pytest.mark.thread_unsafe
def test_reset_keeps_committed_block_and_reopens_the_same_cursor(
    tmp_path: Path,
) -> None:
    asyncio.run(_reset_lifecycle(tmp_path))


async def _reset_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    begin = BeginNodeStep(uow)
    reset = ResetNodeStep(uow)
    submit = SubmitNodeStep(uow)
    try:
        contract, claimed = await _claimed_node(writer, uow)
        await writer.submit(lambda connection: _seed_attempt(connection, contract))

        spec = await begin.begin(_human(), _NODE, _ATTEMPT, claimed.fence)
        assert spec.cursor is L2StepCursor.SPEC
        assert spec.next_seq == 1

        receipt = await submit.submit(
            _human(),
            _ATTEMPT,
            claimed.fence,
            _SPEC_REQUEST,
            StepSubmission(L2StepCursor.SPEC, "d" * 64),
        )
        assert receipt.seq == 1
        assert receipt.cursor is L2StepCursor.PATCH
        assert _blocks(path) == ((1, L2StepCursor.SPEC),)
        assert _replays(path) == 1

        draft = await begin.begin(_human(), _NODE, _ATTEMPT, claimed.fence)
        assert draft.cursor is L2StepCursor.PATCH
        assert draft.next_seq == 2
        assert draft.fence == claimed.fence

        first = await reset.reset_open_step(
            _human(),
            _ATTEMPT,
            L2StepCursor.PATCH,
            claimed.fence,
        )
        second = await reset.reset_open_step(
            _human(),
            _ATTEMPT,
            L2StepCursor.PATCH,
            claimed.fence,
        )

        assert first.cursor is L2StepCursor.PATCH
        assert first.step is L2StepCursor.PATCH
        assert first.open
        assert first.next_seq == 2
        assert first.seq == 2
        assert first.fence == claimed.fence
        assert first.attempt_id == _ATTEMPT
        assert first.node_id == _NODE
        assert first.open_step_key == open_step_digest(
            _ATTEMPT,
            L2StepCursor.PATCH,
            claimed.fence,
        )
        assert first.digest == draft.open_step_key
        assert first.context == draft.context
        assert second == first
        assert _blocks(path) == ((1, L2StepCursor.SPEC),)
        assert _replays(path) == 1

        after = await begin.begin(_human(), _NODE, _ATTEMPT, claimed.fence)
        assert after.cursor is L2StepCursor.PATCH
        assert after.next_seq == 2
        assert after.open_step_key == first.open_step_key
        assert after.context == first.context
        assert _blocks(path) == ((1, L2StepCursor.SPEC),)
        assert _replays(path) == 1
    finally:
        await writer.aclose()

    reopened = _writer(path)
    restarted_begin = BeginNodeStep(SqlitePlanUnitOfWork(_PROJECT, reopened))
    restarted_reset = ResetNodeStep(SqlitePlanUnitOfWork(_PROJECT, reopened))
    try:
        restarted = await restarted_reset.reset_open_step(
            _human(),
            _ATTEMPT,
            L2StepCursor.PATCH,
            claimed.fence,
        )
        assert restarted.open_step_key == first.open_step_key
        assert restarted.context == first.context
        assert _blocks(path) == ((1, L2StepCursor.SPEC),)
        assert _replays(path) == 1
        again = await restarted_begin.begin(_human(), _NODE, _ATTEMPT, claimed.fence)
        assert again.cursor is L2StepCursor.PATCH
        assert again.next_seq == 2
        assert again.open_step_key == first.open_step_key
    finally:
        await reopened.aclose()


@pytest.mark.thread_unsafe
def test_reset_refusals_leave_the_committed_chain_readable(tmp_path: Path) -> None:
    asyncio.run(_reset_refusals(tmp_path))


async def _reset_refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    reset = ResetNodeStep(uow)
    submit = SubmitNodeStep(uow)
    try:
        contract, claimed = await _claimed_node(writer, uow)
        await writer.submit(lambda connection: _seed_attempt(connection, contract))
        await writer.submit(
            lambda connection: _seed_attempt(
                connection,
                contract,
                attempt_id=_STALE_ATTEMPT,
                attempt_no=2,
            ),
        )
        _ = await submit.submit(
            _human(),
            _ATTEMPT,
            claimed.fence,
            _SPEC_REQUEST,
            StepSubmission(L2StepCursor.SPEC, "d" * 64),
        )
        before = (_blocks(path), _replays(path))
        assert before == (((1, L2StepCursor.SPEC),), 1)

        with pytest.raises(AconsoleError) as foreign:
            _ = await reset.reset_open_step(
                _Principal(_OTHER_PROJECT),
                _ATTEMPT,
                L2StepCursor.PATCH,
                claimed.fence,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"

        for bad_attempt in ("", "bad\x00attempt"):
            with pytest.raises(AconsoleError) as attempt:
                _ = await reset.reset_open_step(
                    _human(),
                    bad_attempt,
                    L2StepCursor.PATCH,
                    claimed.fence,
                )
            assert attempt.value.code is ErrorCode.INVALID_PARAMS
            assert attempt.value.details["check"] == "attempt_id"

        for bad_fence in (-1, True, "1"):
            with pytest.raises(AconsoleError) as fence:
                _ = await reset.reset_open_step(
                    _human(),
                    _ATTEMPT,
                    L2StepCursor.PATCH,
                    bad_fence,  # pyright: ignore[reportArgumentType]
                )
            assert fence.value.code is ErrorCode.INVALID_PARAMS
            assert fence.value.details["check"] == "fence"

        for bad_cursor in ("", "SPEC", "unknown", None):
            with pytest.raises(AconsoleError) as cursor:
                _ = await reset.reset_open_step(
                    _human(),
                    _ATTEMPT,
                    bad_cursor,  # pyright: ignore[reportArgumentType]
                    claimed.fence,
                )
            assert cursor.value.code is ErrorCode.INVALID_PARAMS
            assert cursor.value.details["check"] == "cursor"

        with pytest.raises(AconsoleError) as stale:
            _ = await reset.reset_open_step(
                _human(),
                _ATTEMPT,
                L2StepCursor.PATCH,
                claimed.fence - 1,
            )
        assert stale.value.code is ErrorCode.LEASE_STALE_FENCE
        assert stale.value.details["check"] == "fence"

        with pytest.raises(AconsoleError) as wrong:
            _ = await reset.reset_open_step(
                _human(),
                _ATTEMPT,
                L2StepCursor.SPEC,
                claimed.fence,
            )
        assert wrong.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert wrong.value.details["check"] == "cursor"
        assert wrong.value.details["current_cursor"] == "patch"
        assert wrong.value.details["requested_cursor"] == "spec"

        with pytest.raises(AconsoleError) as current:
            _ = await reset.reset_open_step(
                _human(),
                _STALE_ATTEMPT,
                L2StepCursor.PATCH,
                claimed.fence,
            )
        assert current.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert current.value.details["check"] == "current_attempt"

        with pytest.raises(AconsoleError) as missing:
            _ = await reset.reset_open_step(
                _human(),
                "att_h21_missing",
                L2StepCursor.PATCH,
                claimed.fence,
            )
        assert missing.value.code is ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "attempt_id"
        assert (_blocks(path), _replays(path)) == before

        await writer.submit(
            lambda connection: connection.execute(
                "UPDATE node_attempts SET status = 'passed' WHERE attempt_id = ?",
                (_ATTEMPT,),
            ).close(),
        )
        with pytest.raises(AconsoleError) as finished:
            _ = await reset.reset_open_step(
                _human(),
                _ATTEMPT,
                L2StepCursor.PATCH,
                claimed.fence,
            )
        assert finished.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert finished.value.details["check"] == "attempt_status"
        assert (_blocks(path), _replays(path)) == before
    finally:
        await writer.aclose()


async def _claimed_node(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
) -> tuple[str, LeaseReceipt]:
    await writer.submit(lambda connection: save_plan(connection, _draft()))
    frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), ())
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


def _blocks(path: Path) -> tuple[tuple[int, L2StepCursor], ...]:
    connection = sqlite3.connect(path)
    try:
        rows = cast(
            "list[tuple[object, object]]",
            connection.execute(
                "SELECT seq, step FROM node_step_blocks WHERE attempt_id = ? ORDER BY seq",
                (_ATTEMPT,),
            ).fetchall(),
        )
    finally:
        connection.close()
    blocks: list[tuple[int, L2StepCursor]] = []
    for seq, step in rows:
        if not isinstance(seq, int) or not isinstance(step, str):
            raise AssertionError("node_step_blocks row has an unexpected shape")
        blocks.append((seq, L2StepCursor(step)))
    return tuple(blocks)


def _replays(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        row = cast(
            "tuple[object, ...] | None",
            connection.execute(
                "SELECT COUNT(*) FROM operation_replays WHERE operation = 'attempt.append_step'",
            ).fetchone(),
        )
    finally:
        connection.close()
    assert row is not None
    count = row[0]
    assert isinstance(count, int)
    return count


def _draft() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H21 reset step"),
        nodes=(
            PlanNode(
                node_id=_NODE,
                plan_id=_PLAN,
                node_key="N",
                level=1,
                paths=("src/h21.py",),
                title="N",
                description=_TARGET_SOURCE,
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
    return (FreezeContractItem("N", 1, ("src/h21.py",)),)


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
