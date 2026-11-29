"""D18: restore and save a frozen plan graph inside one project scope.

The test uses the real state revision 0002 graph. One L0 and two L1 nodes with
an edge and recovery fields survive a writer commit and a fresh read. Stable
node ids stay distinct from logical node keys, parent links stay attached to
the right rows, and both edge endpoints stay inside the plan. A foreign edge
endpoint is rejected. A failure on the last edge leaves the original graph.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_repository import PlanRepository, save_plan
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_d18"
_OTHER_PROJECT = "prj_d18_other"
_PLAN = "pln_d18"
_L0 = "nod_d18_l0"
_L1_A = "nod_d18_l1_a"
_L1_B = "nod_d18_l1_b"
_FOREIGN_PLAN = "pln_d18_foreign"
_FOREIGN_NODE = "nod_d18_foreign"
_NOW_MS = 1_700_000_000_000


@pytest.mark.thread_unsafe
def test_frozen_graph_round_trips_after_commit(tmp_path: Path) -> None:
    asyncio.run(_round_trip(tmp_path))


async def _round_trip(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    original = _graph()
    try:
        await writer.submit(lambda connection: save_plan(connection, original))
        reader = open_project_reader(path)
        try:
            loaded = PlanRepository(reader).load(_PROJECT, _PLAN)
        finally:
            reader.close()

        assert loaded is not None
        _assert_graph(loaded, original)
        assert loaded.project_id == _PROJECT
        assert loaded.topology.phase is TopologyPhase.FROZEN
        assert loaded.topology.contract_sha256 == original.topology.contract_sha256
        assert loaded.topology.gates_sha256 == original.topology.gates_sha256
        assert loaded.frozen_at_epoch_ms == _NOW_MS + 9
        assert loaded.topology.baseline_nodes == 3
        assert loaded.topology.gross_added == 1
        assert loaded.topology.growth_limit_ratio == 0.25

        by_key = loaded.nodes_by_key
        assert by_key["L0"].node_id == _L0
        assert by_key["L1-A"].node_id == _L1_A
        assert by_key["L1-B"].node_id == _L1_B
        assert by_key["L0"].node_id != "L0"
        assert by_key["L1-A"].parent_node_id == _L0
        assert by_key["L1-B"].parent_node_id == _L0
        assert loaded.parents == {
            _L0: None,
            _L1_A: _L0,
            _L1_B: _L0,
        }

        # Recovery fields are concrete typed values after the mapper pass.
        assert by_key["L0"].status is NodeStatus.DONE
        assert by_key["L1-A"].status is NodeStatus.VERIFYING
        assert by_key["L1-B"].status is NodeStatus.BLOCKED
        assert by_key["L1-A"].review_required is True
        assert by_key["L1-B"].attempts_used == 4
        assert by_key["L0"].fence == 7
        assert by_key["L0"].lease_id == "lease-l0"
        assert by_key["L0"].lease_expires_at == pytest.approx(1_700_000_000.125)
        assert by_key["L0"].accepted_commit_oid == "a" * 40
        assert by_key["L0"].accepted_report_ref == "report://d18/l0"
        assert by_key["L1-B"].superseded_by_node_id == "nod_d18_replacement"
        assert by_key["L1-A"].model_override == "model-d18"

        assert [(edge.src_node_id, edge.dst_node_id, edge.kind) for edge in loaded.edges] == [
            (_L0, _L1_A, "blocks"),
            (_L1_A, _L1_B, "informs"),
        ]

        # Saving the restored aggregate again is a stable round trip.
        await writer.submit(lambda connection: save_plan(connection, loaded))
        pool = SqliteReadPool(path, size=1, connect=open_project_reader)
        try:
            again = PlanRepository(pool).load(_PROJECT, _PLAN)
        finally:
            pool.close()
        assert again is not None
        _assert_graph(again, original)
        assert again.nodes == loaded.nodes
        assert again.edges == loaded.edges
        assert again.topology == loaded.topology

        # A different project cannot see the plan or re-use its topology.
        scoped_reader = open_project_reader(path)
        try:
            assert PlanRepository(scoped_reader).load(_OTHER_PROJECT, _PLAN) is None
        finally:
            scoped_reader.close()
        foreign = replace(loaded, project_id=_OTHER_PROJECT)
        with pytest.raises(sqlite3.IntegrityError, match="another project"):
            await writer.submit(lambda connection: save_plan(connection, foreign))
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_foreign_edge_endpoint_is_rejected(tmp_path: Path) -> None:
    asyncio.run(_foreign_endpoint(tmp_path))


async def _foreign_endpoint(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    writer = _writer(path)
    try:
        await writer.submit(lambda connection: save_plan(connection, _graph()))
        await writer.submit(lambda connection: save_plan(connection, _foreign_graph()))

        def link_foreign(connection: sqlite3.Connection) -> None:
            _ = connection.execute(
                "INSERT INTO plan_edges (src_node_id, dst_node_id, kind) VALUES (?, ?, ?)",
                (_L0, _FOREIGN_NODE, "blocks"),
            ).close()

        await writer.submit(link_foreign)
        reader = open_project_reader(path)
        try:
            with pytest.raises(sqlite3.IntegrityError, match="endpoint"):
                _ = PlanRepository(reader).load(_PROJECT, _PLAN)
        finally:
            reader.close()
    finally:
        await writer.aclose()


@pytest.mark.thread_unsafe
def test_last_edge_failure_keeps_the_original_graph(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    connection = open_project_writer(path)
    try:
        save_plan(connection, _graph())
        _ = connection.execute(
            """
            CREATE TRIGGER fail_last_edge
            BEFORE INSERT ON plan_edges
            WHEN (SELECT COUNT(*) FROM plan_edges) >= 2
            BEGIN
                SELECT RAISE(ABORT, 'last edge failed');
            END
            """
        ).close()
        _ = connection.execute("BEGIN IMMEDIATE").close()
        try:
            mutated = _mutated_graph()
            with pytest.raises(sqlite3.IntegrityError, match="last edge failed"):
                save_plan(connection, mutated)
        finally:
            _ = connection.execute("ROLLBACK").close()

        loaded = PlanRepository(connection).load(_PROJECT, _PLAN)
        assert loaded is not None
        _assert_graph(loaded, _graph())
        assert all(node.node_id != "nod_d18_new" for node in loaded.nodes)
        assert len(loaded.edges) == 2
    finally:
        connection.close()


@pytest.mark.thread_unsafe
def test_unknown_status_is_an_integrity_error(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    connection = open_project_writer(path)
    try:
        save_plan(connection, _graph())
        _ = connection.execute("PRAGMA ignore_check_constraints = ON").close()
        try:
            _ = connection.execute(
                "UPDATE plan_nodes SET status = 'paused' WHERE node_id = ?",
                (_L1_A,),
            ).close()
        finally:
            _ = connection.execute("PRAGMA ignore_check_constraints = OFF").close()
        with pytest.raises(sqlite3.IntegrityError, match="unknown value"):
            _ = PlanRepository(connection).load(_PROJECT, _PLAN)
    finally:
        connection.close()


def _graph() -> PlanAggregate:
    topology = PlanTopology(
        plan_id=_PLAN,
        title="D18 frozen graph",
        phase=TopologyPhase.FROZEN,
        baseline_nodes=3,
        gross_added=1,
        growth_limit_ratio=0.25,
        contract_sha256="c" * 64,
        gates_sha256="g" * 64,
    )
    root = PlanNode(
        node_id=_L0,
        plan_id=_PLAN,
        node_key="L0",
        level=0,
        paths=("src",),
        title="Root perimeter",
        description="One L0 perimeter",
        status=NodeStatus.DONE,
        review_required=True,
        attempts_used=2,
        priority=1.5,
        lease_id="lease-l0",
        fence=7,
        lease_tab_id="tab-l0",
        lease_expires_at=1_700_000_000.125,
        accepted_commit_oid="a" * 40,
        accepted_report_ref="report://d18/l0",
        model_override="model-root",
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS + 1,
    )
    first = PlanNode(
        node_id=_L1_A,
        plan_id=_PLAN,
        node_key="L1-A",
        level=1,
        paths=("src/a.py",),
        artifact_paths=("reports/a.md",),
        title="First leaf",
        status=NodeStatus.VERIFYING,
        review_required=True,
        attempts_used=1,
        priority=0.5,
        lease_id="lease-a",
        fence=3,
        lease_tab_id="tab-a",
        lease_expires_at=1_700_000_001.5,
        model_override="model-d18",
        parent_node_id=_L0,
        created_at_epoch_ms=_NOW_MS + 2,
        updated_at_epoch_ms=_NOW_MS + 3,
    )
    second = PlanNode(
        node_id=_L1_B,
        plan_id=_PLAN,
        node_key="L1-B",
        level=1,
        paths=("src/b.py",),
        title="Second leaf",
        status=NodeStatus.BLOCKED,
        max_attempts=4,
        attempts_used=4,
        priority=0.1,
        fence=4,
        accepted_commit_oid="b" * 40,
        accepted_report_ref="report://d18/b",
        superseded_by_node_id="nod_d18_replacement",
        parent_node_id=_L0,
        created_at_epoch_ms=_NOW_MS + 4,
        updated_at_epoch_ms=_NOW_MS + 5,
    )
    edges = (
        PlanEdge(_L1_A, _L1_B, "informs"),
        PlanEdge(_L0, _L1_A, "blocks"),
    )
    return PlanAggregate(
        topology=topology,
        nodes=(root, first, second),
        edges=edges,
        project_id=_PROJECT,
        frozen_at_epoch_ms=_NOW_MS + 9,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS + 8,
    )


def _foreign_graph() -> PlanAggregate:
    topology = PlanTopology(_FOREIGN_PLAN, "Foreign", TopologyPhase.FROZEN)
    node = PlanNode(
        node_id=_FOREIGN_NODE,
        plan_id=_FOREIGN_PLAN,
        node_key="FOREIGN",
        level=1,
        paths=("other",),
        title="Foreign node",
    )
    return PlanAggregate(
        topology=topology,
        nodes=(node,),
        edges=(),
        project_id=_PROJECT,
        frozen_at_epoch_ms=_NOW_MS,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _mutated_graph() -> PlanAggregate:
    base = _graph()
    added = PlanNode(
        node_id="nod_d18_new",
        plan_id=_PLAN,
        node_key="L1-C",
        level=1,
        paths=("src/c.py",),
        title="Third leaf",
        parent_node_id=_L0,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
    return replace(
        base,
        nodes=(*base.nodes, added),
        edges=(*base.edges, PlanEdge(_L0, "nod_d18_new", "blocks")),
    )


def _assert_graph(actual: PlanAggregate, expected: PlanAggregate) -> None:
    expected_nodes = sorted(expected.nodes, key=lambda node: node.node_id)
    expected_edges = sorted(expected.edges, key=lambda edge: (edge.src_node_id, edge.dst_node_id))
    assert actual.nodes == tuple(expected_nodes)
    assert actual.edges == tuple(expected_edges)
    assert actual.topology.plan_id == expected.topology.plan_id
    assert actual.topology.title == expected.topology.title
    assert actual.topology.phase is expected.topology.phase
    assert actual.topology.baseline_nodes == expected.topology.baseline_nodes
    assert actual.topology.gross_added == expected.topology.gross_added
    assert actual.topology.growth_limit_ratio == expected.topology.growth_limit_ratio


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
