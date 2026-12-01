"""H10: record a manual extension of an already frozen plan.

A real state database and the published writer are used throughout. The plan is
frozen by H01 with a baseline of ten nodes, so the domain cap allows exactly two
single-node additions. Both committed additions move only ``gross_added``; the
third raises ``PLAN_FROZEN`` and the writer rolls the counter and graph back.
Agent, foreign-project, missing-plan, and non-positive-count requests are
rejected before any stored row changes. The H07 replacement flag stays outside
the growth budget.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.register_plan_addition import RegisterPlanAddition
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

_PROJECT = "prj_h10"
_OTHER_PROJECT = "prj_h10_other"
_PLAN = "pln_h10"
_MISSING_PLAN = "pln_h10_missing"
_ROOT = "nod_h10_root"
_NOW_MS = 1_700_000_000_000
_LEAF_COUNT = 9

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
def test_third_addition_is_rejected_without_mutating_the_frozen_plan(
    tmp_path: Path,
) -> None:
    asyncio.run(_third_addition_rejected(tmp_path))


async def _third_addition_rejected(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    try:
        await writer.submit(lambda connection: save_plan(connection, _draft()))
        frozen = await FreezePlan(uow).execute(_human(), _PLAN, _items(), _edges())
        assert frozen.phase is TopologyPhase.FROZEN
        assert frozen.baseline_nodes == 10

        add = RegisterPlanAddition(uow)
        first = await add.execute(_human(), _PLAN, 1)
        assert first.plan_id == _PLAN
        assert first.phase is TopologyPhase.FROZEN
        assert first.baseline_nodes == 10
        assert first.gross_added == 1
        assert first.applied_count == 1
        assert first.max_gross_added == 2

        second = await add.execute(_human(), _PLAN, 1)
        assert second.gross_added == 2
        assert second.max_gross_added == 2

        before = _read(path)
        assert before.topology.gross_added == 2
        assert before.topology.baseline_nodes == 10
        assert before.topology.phase is TopologyPhase.FROZEN
        assert len(before.nodes) == 10
        assert len(before.edges) == 9
        snapshot = (
            before.topology,
            before.nodes,
            before.edges,
            before.updated_at_epoch_ms,
        )

        with pytest.raises(AconsoleError) as exceeded:
            _ = await add.execute(_human(), _PLAN, 1)
        assert exceeded.value.code == ErrorCode.PLAN_FROZEN
        assert "max 2" in exceeded.value.message
        _assert_unchanged(_read(path), snapshot)

        with pytest.raises(AconsoleError) as agent:
            _ = await add.execute(
                _Principal(_PROJECT, ActorRole.AGENT),
                _PLAN,
                1,
            )
        assert agent.value.code == ErrorCode.ROLE_FORBIDDEN
        _assert_unchanged(_read(path), snapshot)

        for count in (0, -1, True):
            with pytest.raises(AconsoleError) as invalid:
                _ = await add.execute(_human(), _PLAN, count)
            assert invalid.value.code == ErrorCode.INVALID_PARAMS
            _assert_unchanged(_read(path), snapshot)

        with pytest.raises(AconsoleError) as foreign:
            _ = await add.execute(
                _Principal(_OTHER_PROJECT, ActorRole.HUMAN),
                _PLAN,
                1,
            )
        assert foreign.value.code == ErrorCode.INGEST_UNAUTHORIZED
        _assert_unchanged(_read(path), snapshot)

        with pytest.raises(AconsoleError) as missing:
            _ = await add.execute(_human(), _MISSING_PLAN, 1)
        assert missing.value.code == ErrorCode.INVALID_PARAMS
        _assert_unchanged(_read(path), snapshot)
    finally:
        await writer.aclose()

    reopened = _read(path)
    assert reopened.topology.gross_added == 2
    assert reopened.topology.baseline_nodes == 10
    assert len(reopened.nodes) == 10
    assert len(reopened.edges) == 9


def test_h07_replacement_stays_outside_the_growth_budget() -> None:
    topology = PlanTopology(
        _PLAN,
        "H10 replacement probe",
        phase=TopologyPhase.FROZEN,
        baseline_nodes=10,
        gross_added=2,
        growth_limit_ratio=0.20,
    )

    with pytest.raises(AconsoleError) as exceeded:
        topology.register_manual_addition(ActorRole.HUMAN, 1)
    assert exceeded.value.code == ErrorCode.PLAN_FROZEN

    topology.register_manual_addition(ActorRole.HUMAN, 100, is_replacement=True)
    assert topology.gross_added == 2
    assert topology.phase is TopologyPhase.FROZEN


def _assert_unchanged(
    plan: PlanAggregate,
    snapshot: tuple[PlanTopology, tuple[PlanNode, ...], tuple[PlanEdge, ...], int],
) -> None:
    topology, nodes, edges, updated_at = snapshot
    assert plan.topology == topology
    assert plan.nodes == nodes
    assert plan.edges == edges
    assert plan.updated_at_epoch_ms == updated_at


def _items() -> tuple[FreezeContractItem, ...]:
    root = FreezeContractItem(
        "ROOT",
        0,
        ("src",),
        invariants="public surface stays stable",
        gate_profile=_GATE,
        artifact_paths=("reports/h10-root.md",),
    )
    leaves = tuple(
        FreezeContractItem(
            f"LEAF_{index}",
            1,
            (f"src/leaf_{index}.py",),
            parent_paths=("src",),
            artifact_paths=(f"reports/h10-leaf-{index}.md",),
        )
        for index in range(_LEAF_COUNT)
    )
    return (root, *leaves)


def _edges() -> tuple[PlanEdge, ...]:
    return tuple(PlanEdge(_ROOT, f"{_ROOT}_{index}", "blocks") for index in range(_LEAF_COUNT))


def _draft() -> PlanAggregate:
    root = PlanNode(
        node_id=_ROOT,
        plan_id=_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Root",
        status=NodeStatus.PENDING,
    )
    leaves = tuple(
        PlanNode(
            node_id=f"{_ROOT}_{index}",
            plan_id=_PLAN,
            node_key=f"LEAF_{index}",
            level=1,
            paths=(f"src/leaf_{index}.py",),
            title=f"Leaf {index}",
            parent_node_id=_ROOT,
            status=NodeStatus.PENDING,
        )
        for index in range(_LEAF_COUNT)
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "H10 baseline 10"),
        nodes=(root, *leaves),
        edges=_edges(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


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
