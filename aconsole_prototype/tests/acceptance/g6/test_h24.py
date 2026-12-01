"""H24: save a valid draft graph once per expected revision.

The test uses the real state database, the D18 graph repository, the D19
optimistic-lock table, and the published writer. Existing node keys keep their
stable ids while new keys receive fresh ids. Two authors that submit revision 1
produce one revision 2 and one canonical conflict. A failure on the second node
insert rolls the graph and the replay back; the same request then applies
exactly one graph. A confirmed request replayed after a writer restart returns
the first set of ids.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.draft_graph_dto import (
    DraftEdge,
    DraftGraph,
    DraftNode,
    DraftReceipt,
)
from application.use_cases.save_draft_plan import SaveDraftPlan
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_draft_uow import SqlitePlanDraftUnitOfWork
from infrastructure.persistence.plan_repository import PlanRepository, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h24"
_PLAN = "pln_h24"
_ROOT = "nod_h24_root"
_EDITOR_A = "editor_h24_a"
_EDITOR_B = "editor_h24_b"
_NOW_MS = 1_700_000_000_000


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor_id: str


@pytest.mark.thread_unsafe
def test_repeat_after_restart_returns_the_same_ids(tmp_path: Path) -> None:
    asyncio.run(_repeat_after_restart(tmp_path))


async def _repeat_after_restart(tmp_path: Path) -> None:
    path = _state(tmp_path)
    writer = _writer(path)
    draft = _two_node_draft()
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft_plan()))
        first = await SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, writer)).execute(
            _principal(_EDITOR_A),
            _PLAN,
            "req_h24_repeat",
            1,
            draft,
        )

        assert first.revision == 2
        assert first.request_id == "req_h24_repeat"
        by_key = first.node_id_by_key
        assert by_key["ROOT"] == _ROOT
        assert by_key["LEAF"].startswith("nod_")
        assert first.edges == ((_ROOT, by_key["LEAF"]),)
        _assert_stored(path, revision=2, keys=("LEAF", "ROOT"))
        assert _replay_count(path) == 1
    finally:
        await writer.aclose()

    restarted = _writer(path)
    try:
        second = await SaveDraftPlan(SqlitePlanUnitOfWork(_PROJECT, restarted)).execute(
            _principal(_EDITOR_A),
            _PLAN,
            "req_h24_repeat",
            1,
            draft,
        )

        assert second == first
        assert _replay_count(path) == 1
        stored = _load(path)
        assert stored.topology.draft_revision == 2
        assert stored.nodes_by_key["ROOT"].node_id == _ROOT
        assert stored.nodes_by_key["LEAF"].node_id == first.node_id("LEAF")
    finally:
        await restarted.aclose()


@pytest.mark.thread_unsafe
def test_two_authors_with_revision_one_produce_one_revision_two(tmp_path: Path) -> None:
    asyncio.run(_two_authors(tmp_path))


async def _two_authors(tmp_path: Path) -> None:
    path = _state(tmp_path)
    writer = _writer(path)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft_plan()))
        save = SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, writer))

        results = await asyncio.gather(
            save.execute(
                _principal(_EDITOR_A),
                _PLAN,
                "req_h24_a",
                1,
                _two_node_draft("LEAF-A"),
            ),
            save.execute(
                _principal(_EDITOR_B),
                _PLAN,
                "req_h24_b",
                1,
                _two_node_draft("LEAF-B"),
            ),
            return_exceptions=True,
        )

        receipts = [item for item in results if isinstance(item, DraftReceipt)]
        conflicts = [item for item in results if isinstance(item, AconsoleError)]
        assert len(receipts) == 1
        assert len(conflicts) == 1
        assert conflicts[0].code == ErrorCode.NODE_VERSION_CONFLICT
        assert conflicts[0].details["check"] == "draft_revision"
        assert conflicts[0].details["expected_revision"] == 1
        assert conflicts[0].details["current_revision"] == 2

        winner = receipts[0]
        assert winner.revision == 2
        stored = _load(path)
        assert stored.topology.draft_revision == 2
        assert len(stored.edges) == 1
        assert _replay_count(path) == 1
        winning_leaf = "LEAF-A" if "LEAF-A" in winner.node_id_by_key else "LEAF-B"
        _assert_stored(path, revision=2, keys=(winning_leaf, "ROOT"))
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_second_node_failure_rolls_back_then_retry_applies_one_graph(tmp_path: Path) -> None:
    asyncio.run(_rollback_and_retry(tmp_path))


async def _rollback_and_retry(tmp_path: Path) -> None:
    path = _state(tmp_path)
    writer = _writer(path)
    draft = _two_node_draft("BROKEN")
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft_plan()))
        await writer.submit(_install_failure_trigger)
        save = SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, writer))

        with pytest.raises(sqlite3.IntegrityError, match="second node failed"):
            _ = await save.execute(
                _principal(_EDITOR_A),
                _PLAN,
                "req_h24_retry",
                1,
                draft,
            )

        rolled_back = _load(path)
        assert rolled_back.topology.draft_revision == 1
        assert tuple(sorted(rolled_back.nodes_by_key)) == ("ROOT",)
        assert rolled_back.edges == ()
        assert _replay_count(path) == 0

        await writer.submit(_drop_failure_trigger)
        receipt = await save.execute(
            _principal(_EDITOR_A),
            _PLAN,
            "req_h24_retry",
            1,
            draft,
        )

        assert receipt.revision == 2
        assert receipt.node_id("ROOT") == _ROOT
        assert receipt.node_id("BROKEN") is not None
        _assert_stored(path, revision=2, keys=("BROKEN", "ROOT"))
        assert _replay_count(path) == 1
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_invalid_candidates_and_stale_revision_do_not_write(tmp_path: Path) -> None:
    asyncio.run(_invalid_candidates(tmp_path))


async def _invalid_candidates(tmp_path: Path) -> None:
    path = _state(tmp_path)
    writer = _writer(path)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft_plan()))
        save = SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, writer))

        with pytest.raises(AconsoleError) as stale:
            _ = await save.execute(
                _principal(_EDITOR_A),
                _PLAN,
                "req_h24_stale",
                0,
                _two_node_draft(),
            )
        assert stale.value.code == ErrorCode.NODE_VERSION_CONFLICT
        _assert_stored(path, revision=1, keys=("ROOT",))

        unknown = DraftGraph(
            nodes=(_draft_node("ROOT", 0, "src"),),
            edges=(DraftEdge("ROOT", "MISSING"),),
        )
        with pytest.raises(AconsoleError) as missing:
            _ = await save.execute(
                _principal(_EDITOR_A),
                _PLAN,
                "req_h24_unknown",
                1,
                unknown,
            )
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        assert missing.value.details["unknown"] == ("MISSING",)
        _assert_stored(path, revision=1, keys=("ROOT",))

        cyclic = DraftGraph(
            nodes=(
                _draft_node("A", 0, "src/a.py"),
                _draft_node("B", 1, "src/b.py"),
            ),
            edges=(DraftEdge("A", "B"), DraftEdge("B", "A")),
        )
        with pytest.raises(AconsoleError) as cycle:
            _ = await save.execute(
                _principal(_EDITOR_A),
                _PLAN,
                "req_h24_cycle",
                1,
                cyclic,
            )
        assert cycle.value.code == ErrorCode.PLAN_CYCLE
        _assert_stored(path, revision=1, keys=("ROOT",))

        duplicate = DraftGraph(
            nodes=(
                _draft_node("ROOT", 0, "src"),
                _draft_node("ROOT", 1, "src/root.py"),
            ),
        )
        with pytest.raises(AconsoleError) as repeated:
            _ = await save.execute(
                _principal(_EDITOR_A),
                _PLAN,
                "req_h24_duplicate",
                1,
                duplicate,
            )
        assert repeated.value.code == ErrorCode.INVALID_PARAMS
        assert repeated.value.details["duplicate"] == "ROOT"
        _assert_stored(path, revision=1, keys=("ROOT",))
        assert _replay_count(path) == 0
    finally:
        await writer.aclose()


def _principal(actor_id: str) -> _Principal:
    return _Principal(_PROJECT, actor_id)


def _draft_plan(revision: int = 1) -> PlanAggregate:
    topology = PlanTopology(
        plan_id=_PLAN,
        title="H24 draft plan",
        phase=TopologyPhase.DRAFT,
        draft_revision=revision,
    )
    root = PlanNode(
        node_id=_ROOT,
        plan_id=_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Root",
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
    return PlanAggregate(
        topology=topology,
        nodes=(root,),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _draft_node(key: str, level: int, path: str) -> DraftNode:
    parent = None if level == 0 else "ROOT"
    return DraftNode(key=key, level=level, paths=(path,), title=key, parent_key=parent)


def _two_node_draft(leaf_key: str = "LEAF") -> DraftGraph:
    return DraftGraph(
        nodes=(
            _draft_node("ROOT", 0, "src"),
            _draft_node(leaf_key, 1, "src/leaf.py"),
        ),
        edges=(DraftEdge("ROOT", leaf_key),),
    )


def _assert_stored(path: Path, *, revision: int, keys: tuple[str, ...]) -> None:
    stored = _load(path)
    assert stored.topology.phase is TopologyPhase.DRAFT
    assert stored.topology.draft_revision == revision
    assert tuple(sorted(stored.nodes_by_key)) == tuple(sorted(keys))


def _install_failure_trigger(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        """
        CREATE TRIGGER fail_second_node
        BEFORE INSERT ON plan_nodes
        WHEN NEW.node_key = 'BROKEN'
        BEGIN
            SELECT RAISE(ABORT, 'second node failed');
        END
        """
    ).close()


def _drop_failure_trigger(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TRIGGER fail_second_node").close()


def _state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _writer(path: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()
    return writer


def _load(path: Path) -> PlanAggregate:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
    assert plan is not None
    return plan


def _replay_count(path: Path) -> int:
    connection = open_project_reader(path)
    try:
        cursor = connection.execute("SELECT COUNT(*) FROM operation_replays")
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    assert _is_row(raw)
    value = raw[0]
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
