"""D20: restore an attempt block chain and keep the cursor after restarts.

The fixture seeds a real state revision with one node and one running attempt.
Two blocks are inserted in reverse sequence order; the reader must return them
ordered by ``seq`` and derive the next cursor from ``NodeAttempt.get_cursor``.
Appending two steps then reopening the database returns the same receipts for
identical request ids, keeps cursor and seq unchanged, and refuses a different
digest under the same request id. A gap, a duplicate seq, and a broken previous
hash are rejected as inconsistent input.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.entities.state_block import StateBlock
from domain.enums.domain_enums import (
    L2StepCursor,
    NodeStatus,
    TopologyPhase,
)
from infrastructure.persistence.attempt_repository import (
    append_step,
    read_attempt,
)
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)

_PROJECT = "prj_d20"
_PLAN = "pln_d20"
_NODE = "nod_d20"
_ATTEMPT = "att_d20"
_ATTEMPT_OTHER = "att_d20_other"
_CONTRACT = "c" * 64
_BASE_OID = "a" * 40
_NOW_MS = 1_700_000_000_000


def test_read_attempt_orders_blocks_and_derives_the_next_cursor(tmp_path: Path) -> None:
    path = _state(tmp_path)
    spec = _block(1, L2StepCursor.SPEC, _BASE_OID, "d" * 64)
    patch = _block(2, L2StepCursor.PATCH, spec.block_hash(), "e" * 64)
    _seed_attempt(path, _ATTEMPT, attempt_no=1, blocks=(patch, spec))

    reader = open_project_reader(path)
    try:
        loaded = read_attempt(reader, _ATTEMPT)
        assert loaded is not None
        assert [block.seq for block in loaded.blocks] == [1, 2]
        assert [block.step for block in loaded.blocks] == [
            L2StepCursor.SPEC,
            L2StepCursor.PATCH,
        ]
        assert loaded.get_cursor() is L2StepCursor.TEST
        assert read_attempt(reader, "att_missing_d20") is None
    finally:
        reader.close()


def test_append_step_replays_after_a_restart(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed_attempt(path, _ATTEMPT, attempt_no=1, blocks=())

    writer = open_project_writer(path)
    try:
        attempt = read_attempt(writer, _ATTEMPT)
        assert attempt is not None
        assert attempt.get_cursor() is L2StepCursor.SPEC

        spec = attempt.record_step(L2StepCursor.SPEC, "d" * 64)
        first = append_step(writer, _ATTEMPT, "req-d20-1", "digest-1", spec)
        assert first.seq == 1
        assert first.step is L2StepCursor.SPEC
        assert first.cursor is L2StepCursor.PATCH
        assert not first.replayed

        patch = attempt.record_step(L2StepCursor.PATCH, "e" * 64)
        second = append_step(writer, _ATTEMPT, "req-d20-2", "digest-2", patch)
        assert second.seq == 2
        assert second.step is L2StepCursor.PATCH
        assert second.cursor is L2StepCursor.TEST
        assert not second.replayed
    finally:
        writer.close()

    writer = open_project_writer(path)
    try:
        restored = read_attempt(writer, _ATTEMPT)
        assert restored is not None
        assert [block.seq for block in restored.blocks] == [1, 2]
        assert restored.get_cursor() is L2StepCursor.TEST

        replay = append_step(writer, _ATTEMPT, "req-d20-2", "digest-2", patch)
        assert replay.replayed
        assert replay.seq == second.seq == 2
        assert replay.step is L2StepCursor.PATCH
        assert replay.cursor is L2StepCursor.TEST
        assert replay.block_id == second.block_id
        assert _block_count(writer, _ATTEMPT) == 2
        assert _cursor(writer) is L2StepCursor.TEST

        with pytest.raises(AconsoleError) as conflict:
            _ = append_step(writer, _ATTEMPT, "req-d20-2", "other-digest", patch)
        assert conflict.value.code is ErrorCode.INVALID_PARAMS
        assert _block_count(writer, _ATTEMPT) == 2

        first_replay = append_step(writer, _ATTEMPT, "req-d20-1", "digest-1", spec)
        assert first_replay.replayed
        assert first_replay.seq == 1
        assert first_replay.cursor is L2StepCursor.PATCH
        assert _block_count(writer, _ATTEMPT) == 2
        assert _cursor(writer) is L2StepCursor.TEST
    finally:
        writer.close()


def test_gap_and_duplicate_seq_are_inconsistent(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed_attempt(path, _ATTEMPT, attempt_no=1, blocks=())

    writer = open_project_writer(path)
    try:
        attempt = read_attempt(writer, _ATTEMPT)
        assert attempt is not None

        gap = _block(2, L2StepCursor.SPEC, _BASE_OID, "d" * 64)
        with pytest.raises(AconsoleError) as gap_error:
            _ = append_step(writer, _ATTEMPT, "req-gap", "digest-gap", gap)
        assert gap_error.value.code is ErrorCode.NODE_TRANSITION_INVALID
        assert _block_count(writer, _ATTEMPT) == 0

        spec = attempt.record_step(L2StepCursor.SPEC, "d" * 64)
        _ = append_step(writer, _ATTEMPT, "req-spec", "digest-spec", spec)

        duplicate = _block(1, L2StepCursor.PATCH, spec.block_hash(), "e" * 64)
        with pytest.raises(AconsoleError) as duplicate_error:
            _ = append_step(writer, _ATTEMPT, "req-duplicate", "digest-dup", duplicate)
        assert duplicate_error.value.code is ErrorCode.NODE_TRANSITION_INVALID

        broken = _block(2, L2StepCursor.PATCH, "f" * 40, "e" * 64)
        with pytest.raises(AconsoleError) as broken_error:
            _ = append_step(writer, _ATTEMPT, "req-broken", "digest-broken", broken)
        assert broken_error.value.code is ErrorCode.NODE_TRANSITION_INVALID

        assert _block_count(writer, _ATTEMPT) == 1
        assert _cursor(writer) is L2StepCursor.PATCH
    finally:
        writer.close()


def test_read_rejects_a_stored_gap(tmp_path: Path) -> None:
    path = _state(tmp_path)
    orphan = _block(2, L2StepCursor.PATCH, _BASE_OID, "e" * 64)
    _seed_attempt(path, _ATTEMPT, attempt_no=1, blocks=(orphan,))

    reader = open_project_reader(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            _ = read_attempt(reader, _ATTEMPT)
    finally:
        reader.close()


def test_blocks_of_another_attempt_are_not_mixed(tmp_path: Path) -> None:
    path = _state(tmp_path)
    first = _block(1, L2StepCursor.SPEC, _BASE_OID, "d" * 64)
    other = _block(1, L2StepCursor.PATCH, _BASE_OID, "e" * 64)
    _seed_attempt(path, _ATTEMPT, attempt_no=1, blocks=(first,))
    _seed_attempt(path, _ATTEMPT_OTHER, attempt_no=2, blocks=(other,))

    reader = open_project_reader(path)
    try:
        loaded = read_attempt(reader, _ATTEMPT_OTHER)
        assert loaded is not None
        assert len(loaded.blocks) == 1
        assert loaded.blocks[0].step is L2StepCursor.PATCH
    finally:
        reader.close()


def _block(
    seq: int,
    step: L2StepCursor,
    previous: str,
    delta: str,
) -> StateBlock:
    return StateBlock(
        seq=seq,
        step=step,
        prev_block_hash=previous,
        contract_sha256=_CONTRACT,
        delta_sha256=delta,
    )


def _node() -> PlanNode:
    return PlanNode(
        node_id=_NODE,
        plan_id=_PLAN,
        node_key="L1-D20",
        level=1,
        paths=("src/attempt.py",),
        title="D20 node",
        status=NodeStatus.IN_PROGRESS,
        version=2,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _graph() -> PlanAggregate:
    topology = PlanTopology(
        plan_id=_PLAN,
        title="D20 graph",
        phase=TopologyPhase.FROZEN,
        baseline_nodes=1,
        contract_sha256=_CONTRACT,
    )
    return PlanAggregate(
        topology=topology,
        nodes=(_node(),),
        edges=(),
        project_id=_PROJECT,
        frozen_at_epoch_ms=_NOW_MS,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _seed_attempt(
    path: Path,
    attempt_id: str,
    *,
    attempt_no: int,
    blocks: tuple[StateBlock, ...],
) -> None:
    connection = open_project_writer(path)
    try:
        connection.execute("BEGIN IMMEDIATE").close()
        try:
            save_plan(connection, _graph(), _PROJECT)
            connection.execute(
                " ".join(
                    (
                        "INSERT INTO node_attempts (",
                        "attempt_id, node_id, attempt_no, base_oid,",
                        "contract_sha256, status, started_at_epoch_ms)",
                        "VALUES (?, ?, ?, ?, ?, 'running', ?)",
                    ),
                ),
                (attempt_id, _NODE, attempt_no, _BASE_OID, _CONTRACT, _NOW_MS),
            ).close()
            for block in blocks:
                _insert_block(connection, attempt_id, block)
        except BaseException:
            connection.execute("ROLLBACK").close()
            raise
        connection.execute("COMMIT").close()
    finally:
        connection.close()


def _insert_block(
    connection: sqlite3.Connection,
    attempt_id: str,
    block: StateBlock,
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO node_step_blocks (",
                "block_id, attempt_id, seq, step, prev_block_hash,",
                "contract_sha256, delta_sha256, receipt_id, diff_stat,",
                "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?)",
            ),
        ),
        (
            f"blk_{attempt_id}_{block.seq}",
            attempt_id,
            block.seq,
            block.step.value,
            block.prev_block_hash,
            block.contract_sha256,
            block.delta_sha256,
            block.receipt_hash,
            _NOW_MS,
        ),
    ).close()


def _block_count(connection: sqlite3.Connection, attempt_id: str) -> int:
    cursor = connection.execute(
        "SELECT COUNT(*) FROM node_step_blocks WHERE attempt_id = ?",
        (attempt_id,),
    )
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    assert isinstance(raw, tuple)
    assert isinstance(raw[0], int)
    return raw[0]


def _cursor(connection: sqlite3.Connection) -> L2StepCursor | None:
    attempt = read_attempt(connection, _ATTEMPT)
    assert attempt is not None
    return attempt.get_cursor()


def _state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path
