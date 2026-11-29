"""H01: freeze a draft plan through the project unit of work.

The draft is stored with D18 and read back through the same project-scoped
repository. An invalid node scope raises before the domain freeze mutates the
topology, so the stored draft keeps its phase, baseline, hashes, nodes, and
edges. A valid freeze writes the baseline, both contract hashes, and the graph
in one writer transaction and survives a fresh database open. A failure on the
last edge rolls the whole graph back; a retry produces one frozen snapshot.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.use_cases.freeze_plan import FreezePlan
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, NodeStatus, TopologyPhase
from domain.policies.gate_profile_spec import GateProfileSpec
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import PlanRepository, save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_h01"
_PLAN = "pln_h01"
_ROOT = "nod_h01_root"
_LEAF = "nod_h01_leaf"
_LEAF_B = "nod_h01_leaf_b"
_NOW_MS = 1_700_000_000_000

_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
).as_mapping()


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    actor: ActorRole


def _human() -> _Principal:
    return _Principal(_PROJECT, ActorRole.HUMAN)


@pytest.mark.thread_unsafe
def test_invalid_scope_rolls_back_then_valid_freeze_persists(tmp_path: Path) -> None:
    asyncio.run(_invalid_then_valid(tmp_path))


async def _invalid_then_valid(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    freeze = FreezePlan(uow)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft()))

        invalid = _valid_items()[1]
        with pytest.raises(AconsoleError) as caught:
            _ = await freeze.execute(
                _human(),
                _PLAN,
                (_valid_items()[0], _invalid_leaf(invalid)),
                _edges(),
            )
        assert caught.value.code == ErrorCode.SCOPE_VIOLATION
        _assert_draft(_read(path))

        with pytest.raises(AconsoleError) as parent_component:
            _ = await freeze.execute(
                _human(),
                _PLAN,
                (_invalid_root(), _valid_items()[1]),
                _edges(),
            )
        assert parent_component.value.code == ErrorCode.SCOPE_VIOLATION
        _assert_draft(_read(path))

        frozen = await freeze.execute(_human(), _PLAN, _valid_items(), _edges())
        assert frozen.phase is TopologyPhase.FROZEN
        assert frozen.baseline_nodes == 2
        assert frozen.contract_sha256 is not None
        assert frozen.gates_sha256 is not None
        assert frozen.frozen_at_epoch_ms is not None

        # A repeat with different contracts and no edges returns the first
        # snapshot instead of rewriting the frozen graph.
        repeated = await freeze.execute(
            _human(),
            _PLAN,
            _changed_items(),
            (),
        )
        assert repeated.topology == frozen.topology
        assert repeated.nodes == frozen.nodes
        assert repeated.edges == frozen.edges
        assert repeated.frozen_at_epoch_ms == frozen.frozen_at_epoch_ms

        reread = _read(path)
        assert reread.topology.phase is TopologyPhase.FROZEN
        assert reread.topology.baseline_nodes == 2
        assert reread.topology.contract_sha256 == frozen.contract_sha256
        assert reread.topology.gates_sha256 == frozen.gates_sha256
        assert reread.frozen_at_epoch_ms == frozen.frozen_at_epoch_ms
        contract = reread.topology.contract_sha256
        gates = reread.topology.gates_sha256
        assert contract is not None
        assert gates is not None
        assert len(contract) == 64
        assert len(gates) == 64
        by_key = reread.nodes_by_key
        assert by_key["ROOT"].artifact_paths == ("reports/h01-root.md",)
        assert by_key["ROOT"].invariants == "public surface stays stable"
        assert by_key["LEAF"].paths == ("src/leaf.py",)
        assert [(edge.src_node_id, edge.dst_node_id) for edge in reread.edges] == [(_ROOT, _LEAF)]
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.topology.contract_sha256 is not None
    assert reopened.topology.baseline_nodes == 2


@pytest.mark.thread_unsafe
def test_last_edge_failure_keeps_draft_and_retry_is_idempotent(tmp_path: Path) -> None:
    asyncio.run(_last_edge_failure(tmp_path))


async def _last_edge_failure(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    freeze = FreezePlan(uow)
    try:
        await writer.submit(lambda connection: save_plan(connection, _two_edge_draft()))

        def add_failing_trigger(connection: sqlite3.Connection) -> None:
            _ = connection.execute(
                """
                CREATE TRIGGER fail_last_edge
                BEFORE INSERT ON plan_edges
                WHEN (SELECT COUNT(*) FROM plan_edges) >= 1
                BEGIN
                    SELECT RAISE(ABORT, 'last edge failed');
                END
                """
            ).close()

        await writer.submit(add_failing_trigger)
        with pytest.raises(sqlite3.IntegrityError, match="last edge failed"):
            _ = await freeze.execute(_human(), _PLAN, _two_edge_items(), _two_edge_edges())

        _assert_draft(_read(path), node_count=3, edge_count=2)

        def drop_trigger(connection: sqlite3.Connection) -> None:
            _ = connection.execute("DROP TRIGGER fail_last_edge").close()

        await writer.submit(drop_trigger)
        frozen = await freeze.execute(
            _human(),
            _PLAN,
            _two_edge_items(),
            _two_edge_edges(),
        )
        assert frozen.baseline_nodes == 3

        reread = _read(path)
        assert reread.topology.phase is TopologyPhase.FROZEN
        assert reread.topology.baseline_nodes == 3
        assert len(reread.nodes) == 3
        assert len(reread.edges) == 2
        assert reread.topology.contract_sha256 == frozen.contract_sha256
        assert reread.topology.gates_sha256 == frozen.gates_sha256
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.topology.phase is TopologyPhase.FROZEN
    assert reopened.topology.baseline_nodes == 3
    assert len(reopened.edges) == 2


@pytest.mark.thread_unsafe
def test_agent_and_foreign_project_cannot_freeze(tmp_path: Path) -> None:
    asyncio.run(_denied_principals(tmp_path))


async def _denied_principals(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft()))
        freeze = FreezePlan(SqlitePlanUnitOfWork(_PROJECT, writer))

        with pytest.raises(AconsoleError) as role:
            _ = await freeze.execute(
                _Principal(_PROJECT, ActorRole.AGENT),
                _PLAN,
                _valid_items(),
                _edges(),
            )
        assert role.value.code == ErrorCode.ROLE_FORBIDDEN

        with pytest.raises(AconsoleError) as scope:
            _ = await freeze.execute(
                _Principal("prj_h01_other", ActorRole.HUMAN),
                _PLAN,
                _valid_items(),
                _edges(),
            )
        assert scope.value.code == ErrorCode.INGEST_UNAUTHORIZED

        _assert_draft(_read(path))
    finally:
        await writer.aclose()


def _valid_items() -> tuple[FreezeContractItem, FreezeContractItem]:
    return (_root_item(), _leaf_item())


def _root_item() -> FreezeContractItem:
    return FreezeContractItem(
        "ROOT",
        0,
        ("src",),
        invariants="public surface stays stable",
        gate_profile=_GATE,
        artifact_paths=("reports/h01-root.md",),
    )


def _leaf_item(path: str = "src/leaf.py") -> FreezeContractItem:
    return FreezeContractItem(
        "LEAF",
        1,
        (path,),
        parent_paths=("src",),
        artifact_paths=("reports/h01-leaf.md",),
    )


def _invalid_leaf(valid: FreezeContractItem) -> FreezeContractItem:
    return FreezeContractItem(
        "LEAF",
        1,
        ("outside/leaf.py",),
        parent_paths=("src",),
        artifact_paths=valid.artifact_paths,
    )


def _invalid_root() -> FreezeContractItem:
    return FreezeContractItem(
        "ROOT",
        0,
        ("../outside",),
        invariants="public surface stays stable",
        gate_profile=_GATE,
        artifact_paths=("reports/h01-root.md",),
    )


def _changed_items() -> tuple[FreezeContractItem, FreezeContractItem]:
    return (
        FreezeContractItem(
            "ROOT",
            0,
            ("other",),
            invariants="changed after freeze",
            gate_profile=_GATE,
            artifact_paths=("reports/other.md",),
        ),
        FreezeContractItem("LEAF", 1, ("other/leaf.py",), parent_paths=("other",)),
    )


def _edges() -> tuple[PlanEdge, ...]:
    return (PlanEdge(_ROOT, _LEAF, "blocks"),)


def _two_edge_items() -> tuple[FreezeContractItem, FreezeContractItem, FreezeContractItem]:
    return (
        _root_item(),
        _leaf_item(),
        FreezeContractItem("LEAF-B", 1, ("src/leaf_b.py",), parent_paths=("src",)),
    )


def _two_edge_edges() -> tuple[PlanEdge, ...]:
    return (PlanEdge(_ROOT, _LEAF, "blocks"), PlanEdge(_ROOT, _LEAF_B, "blocks"))


def _draft() -> PlanAggregate:
    root, leaf = _draft_nodes()
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H01 draft"),
        nodes=(root, leaf),
        edges=_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _two_edge_draft() -> PlanAggregate:
    root, leaf = _draft_nodes()
    extra = _leaf_node(_LEAF_B, "LEAF-B", "src/leaf_b.py")
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H01 draft"),
        nodes=(root, leaf, extra),
        edges=_two_edge_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _draft_nodes() -> tuple[PlanNode, PlanNode]:
    root = PlanNode(
        node_id=_ROOT,
        plan_id=_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Root",
        status=NodeStatus.PENDING,
    )
    leaf = _leaf_node(_LEAF, "LEAF", "src/leaf.py")
    return root, leaf


def _leaf_node(node_id: str, node_key: str, path: str) -> PlanNode:
    return PlanNode(
        node_id=node_id,
        plan_id=_PLAN,
        node_key=node_key,
        level=1,
        paths=(path,),
        title=node_key,
        parent_node_id=_ROOT,
        status=NodeStatus.PENDING,
    )


def _assert_draft(
    plan: PlanAggregate,
    *,
    node_count: int = 2,
    edge_count: int = 1,
) -> None:
    assert plan.topology.phase is TopologyPhase.DRAFT
    assert plan.topology.baseline_nodes == 0
    assert plan.topology.gross_added == 0
    assert plan.topology.contract_sha256 is None
    assert plan.topology.gates_sha256 is None
    assert plan.frozen_at_epoch_ms is None
    assert len(plan.nodes) == node_count
    assert len(plan.edges) == edge_count


def _read(path: Path) -> PlanAggregate:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
    assert plan is not None
    return plan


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
