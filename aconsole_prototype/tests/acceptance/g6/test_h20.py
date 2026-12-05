"""H20: open the current L2 cursor only on the live attempt and lease.

The real state database, H01 freeze, H03 claim, D20 attempt chain, I13 shaper,
and H05 submit are used throughout. A handoff advances the stored fence while
the running attempt stays current. Two begins with that fence return one
open-step key and one context. The previous fence is refused before the context
source is called. A successful submit moves the next begin to patch, and a
restart rebuilds the same key from the committed chain.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.context.step_context_shaper import StepContextInputs
from application.use_cases.begin_node_step import BeginNodeStep
from application.use_cases.begin_node_step_dto import OpenStep
from application.use_cases.begin_node_step_payload import open_step_digest
from application.use_cases.begin_node_step_source import SnapshotContextSource
from application.use_cases.claim_node import ClaimNode, LeaseReceipt
from application.use_cases.freeze_plan import FreezePlan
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

_PROJECT = "prj_h20"
_OTHER_PROJECT = "prj_h20_other"
_PLAN = "pln_h20"
_NODE = "nod_h20"
_ATTEMPT = "att_h20"
_STALE_ATTEMPT = "att_h20_other"
_TAB = "tab_h20"
_OTHER_TAB = "tab_h20_other"
_BOOT = "boot_h20"
_OTHER_BOOT = "boot_h20_other"
_LEASE = "lease_h20"
_BASE_OID = "a" * 40
_NOW_MS = 1_700_000_000_000
_REQUEST = "req_h20_spec"
_TARGET_SOURCE = '''"""H20 target module."""


def run() -> str:
    return "open"
'''


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str
    boot_id: str | None = None
    actor: ActorRole = ActorRole.HUMAN


class _CountingSource:
    """A deterministic source that records every context assembly."""

    def __init__(self) -> None:
        self._inner: SnapshotContextSource = SnapshotContextSource()
        self.calls: int = 0

    async def inputs_for(self, step: OpenStep) -> StepContextInputs:
        self.calls += 1
        return await self._inner.inputs_for(step)


def _human(tab_id: str = _TAB, boot_id: str | None = _BOOT) -> _Principal:
    return _Principal(_PROJECT, tab_id, boot_id)


@pytest.mark.thread_unsafe
def test_two_current_begins_share_one_key_and_the_stale_fence_is_refused(
    tmp_path: Path,
) -> None:
    asyncio.run(_open_step_lifecycle(tmp_path))


async def _open_step_lifecycle(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    source = _CountingSource()
    begin = BeginNodeStep(uow, source=source)
    submit = SubmitNodeStep(uow)
    try:
        contract, claimed = await _claimed_node(writer, uow)
        await writer.submit(lambda connection: _seed_attempt(connection, contract))
        await writer.submit(
            lambda connection: _advance_fence(connection, claimed.fence + 1),
        )
        current_fence = claimed.fence + 1

        first = await begin.begin(_human(), _NODE, _ATTEMPT, current_fence)
        second = await begin.begin(_human(), _NODE, _ATTEMPT, current_fence)

        assert first.cursor is L2StepCursor.SPEC
        assert first.step is L2StepCursor.SPEC
        assert first.open
        assert first.next_seq == 1
        assert first.seq == 1
        assert first.fence == current_fence
        assert first.lease_id == _LEASE
        assert first.revision == claimed.version
        assert first.open_step_key == open_step_digest(
            _ATTEMPT,
            L2StepCursor.SPEC,
            current_fence,
        )
        assert first.digest == first.open_step_key
        assert first == second
        assert second.context == first.context
        assert first.context.prefix_sha256 == second.context.prefix_sha256
        assert first.context.graph_slice == _TARGET_SOURCE
        assert first.context.prefix_sha256
        assert source.calls == 1

        with pytest.raises(AconsoleError) as stale:
            _ = await begin.begin(_human(), _NODE, _ATTEMPT, claimed.fence)
        assert stale.value.code is ErrorCode.LEASE_STALE_FENCE
        assert stale.value.details["check"] == "fence"
        assert stale.value.details["received"] == claimed.fence
        assert source.calls == 1

        still_open = await begin.begin(_human(), _NODE, _ATTEMPT, current_fence)
        assert still_open == first
        assert source.calls == 1

        submitted = await submit.submit(
            _human(),
            _ATTEMPT,
            current_fence,
            _REQUEST,
            StepSubmission(L2StepCursor.SPEC, "d" * 64),
        )
        assert submitted.step is L2StepCursor.SPEC
        assert submitted.cursor is L2StepCursor.PATCH

        after = await begin.begin(_human(), _NODE, _ATTEMPT, current_fence)
        assert after.cursor is L2StepCursor.PATCH
        assert after.step is L2StepCursor.PATCH
        assert after.next_seq == 2
        assert after.fence == current_fence
        assert after.open_step_key == open_step_digest(
            _ATTEMPT,
            L2StepCursor.PATCH,
            current_fence,
        )
        assert after.open_step_key != first.open_step_key
        assert after.context != first.context
        assert source.calls == 2

        repeat = await begin.begin(_human(), _NODE, _ATTEMPT, current_fence)
        assert repeat == after
        assert source.calls == 2
    finally:
        await writer.aclose()

    reopened = _writer(path)
    restarted_begin = BeginNodeStep(SqlitePlanUnitOfWork(_PROJECT, reopened))
    try:
        restarted = await restarted_begin.begin(_human(), _NODE, _ATTEMPT, current_fence)
        assert restarted.cursor is L2StepCursor.PATCH
        assert restarted.open_step_key == after.open_step_key
        assert restarted.context == after.context
    finally:
        await reopened.aclose()


@pytest.mark.thread_unsafe
def test_refusals_never_assemble_a_context(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _refusals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    source = _CountingSource()
    begin = BeginNodeStep(uow, source=source)
    clock = _stopwatch()
    expiring = BeginNodeStep(uow, source=source, clock=clock)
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

        with pytest.raises(AconsoleError) as foreign:
            _ = await begin.begin(
                _Principal(_OTHER_PROJECT, _TAB, _BOOT),
                _NODE,
                _ATTEMPT,
                claimed.fence,
            )
        assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
        assert foreign.value.details["check"] == "project"

        for bad_node in ("", "bad\x00node"):
            with pytest.raises(AconsoleError) as node:
                _ = await begin.begin(_human(), bad_node, _ATTEMPT, claimed.fence)
            assert node.value.code is ErrorCode.INVALID_PARAMS
            assert node.value.details["check"] == "node_id"
        for bad_attempt in ("", "bad\x00attempt"):
            with pytest.raises(AconsoleError) as attempt:
                _ = await begin.begin(_human(), _NODE, bad_attempt, claimed.fence)
            assert attempt.value.code is ErrorCode.INVALID_PARAMS
            assert attempt.value.details["check"] == "attempt_id"
        with pytest.raises(AconsoleError) as negative:
            _ = await begin.begin(_human(), _NODE, _ATTEMPT, -1)
        assert negative.value.code is ErrorCode.INVALID_PARAMS
        assert negative.value.details["check"] == "fence"

        with pytest.raises(AconsoleError) as boolean:
            _ = await begin.begin(_human(), _NODE, _ATTEMPT, True)
        assert boolean.value.code is ErrorCode.INVALID_PARAMS
        assert boolean.value.details["check"] == "fence"

        with pytest.raises(AconsoleError) as text_fence:
            _ = await begin.begin(
                _human(),
                _NODE,
                _ATTEMPT,
                "1",  # pyright: ignore[reportArgumentType]
            )
        assert text_fence.value.code is ErrorCode.INVALID_PARAMS
        assert text_fence.value.details["check"] == "fence"
        assert source.calls == 0

        with pytest.raises(AconsoleError) as owner:
            _ = await begin.begin(
                _human(_OTHER_TAB, _BOOT),
                _NODE,
                _ATTEMPT,
                claimed.fence,
            )
        assert owner.value.code is ErrorCode.LEASE_EXPIRED
        assert owner.value.details["check"] == "owner"

        with pytest.raises(AconsoleError) as boot:
            _ = await begin.begin(
                _human(_TAB, _OTHER_BOOT),
                _NODE,
                _ATTEMPT,
                claimed.fence,
            )
        assert boot.value.code is ErrorCode.LEASE_EXPIRED
        assert boot.value.details["check"] == "boot"

        with pytest.raises(AconsoleError) as current:
            _ = await begin.begin(
                _human(),
                _NODE,
                _STALE_ATTEMPT,
                claimed.fence,
            )
        assert current.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert current.value.details["check"] == "current_attempt"

        with pytest.raises(AconsoleError) as missing:
            _ = await begin.begin(_human(), _NODE, "att_h20_missing", claimed.fence)
        assert missing.value.code is ErrorCode.INVALID_PARAMS
        assert missing.value.details["check"] == "attempt_id"

        clock.now = claimed.expires_at + 1.0
        with pytest.raises(AconsoleError) as expired:
            _ = await expiring.begin(_human(), _NODE, _ATTEMPT, claimed.fence)
        assert expired.value.code is ErrorCode.LEASE_EXPIRED
        assert expired.value.details["check"] == "expiry"
        assert source.calls == 0
    finally:
        await writer.aclose()


@dataclass(slots=True)
class _Stopwatch:
    now: float

    def __call__(self) -> float:
        return self.now


def _stopwatch() -> _Stopwatch:
    return _Stopwatch(1_700_000_000.0)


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


def _advance_fence(connection: sqlite3.Connection, next_fence: int) -> None:
    connection.execute(
        "UPDATE plan_nodes SET fence = ? WHERE node_id = ?",
        (next_fence, _NODE),
    ).close()


def _draft() -> PlanAggregate:
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H20 open step"),
        nodes=(
            PlanNode(
                node_id=_NODE,
                plan_id=_PLAN,
                node_key="N",
                level=1,
                paths=("src/h20.py",),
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
    return (FreezeContractItem("N", 1, ("src/h20.py",)),)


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
