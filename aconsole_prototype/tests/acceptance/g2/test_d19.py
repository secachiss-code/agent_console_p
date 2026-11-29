"""D19: update one node state with a stored-version compare-and-set.

The test seeds a real state revision 0007 graph with one node at version 2.
A write with expected version 1 changes no column. A write with expected
version 2 advances the version to 3 and applies the new status. A second
write that still expects 2 changes nothing, whether it runs after the winner
or races it on a second writer connection. A lease-bound write also binds the
previous fence, so a stale fence leaves the row untouched and a correct fence
advances exactly one version. The typed conflict wrapper refuses a stale
write without changing the row.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Thread

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import NodeStatus, TopologyPhase
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.node_repository import (
    save_if_version,
    save_if_version_or_conflict,
)
from infrastructure.persistence.plan_queries import is_row
from infrastructure.persistence.plan_repository import PlanRepository, save_plan
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)

_PROJECT = "prj_d19"
_OTHER_PROJECT = "prj_d19_other"
_PLAN = "pln_d19"
_NODE = "nod_d19"
_NOW_MS = 1_700_000_000_000


def test_stale_expected_version_then_matching_version(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _node())
    connection = open_project_writer(path)
    try:
        before = _row(connection)
        target = replace(_node(), status=NodeStatus.DONE)

        assert save_if_version(connection, _PROJECT, target, 1) == 0
        assert _row(connection) == before
        assert _version(connection) == 2
        assert _status(connection) == NodeStatus.PENDING

        assert save_if_version(connection, _PROJECT, target, 2) == 1
        assert _version(connection) == 3
        assert _status(connection) == NodeStatus.DONE
    finally:
        connection.close()


def test_second_write_with_the_same_expected_version_is_a_no_op(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _node())
    connection = open_project_writer(path)
    try:
        winner = replace(_node(), status=NodeStatus.DONE)
        loser = replace(_node(), status=NodeStatus.VERIFYING)
        assert save_if_version(connection, _PROJECT, winner, 2) == 1
        after_winner = _row(connection)

        assert save_if_version(connection, _PROJECT, loser, 2) == 0
        assert _row(connection) == after_winner
        assert _version(connection) == 3
        assert _status(connection) == NodeStatus.DONE
    finally:
        connection.close()


@pytest.mark.thread_unsafe
def test_two_writers_with_expected_two_produce_one_transition(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _node())
    node = _node()
    barrier = Barrier(2)
    results: list[int] = []

    def write(status: NodeStatus) -> None:
        connection = open_project_writer(path)
        try:
            _ = barrier.wait()
            results.append(save_if_version(connection, _PROJECT, replace(node, status=status), 2))
        finally:
            connection.close()

    first = Thread(target=write, args=(NodeStatus.DONE,))
    second = Thread(target=write, args=(NodeStatus.VERIFYING,))
    first.start()
    second.start()
    first.join()
    second.join()

    assert sorted(results) == [0, 1]
    connection = open_project_writer(path)
    try:
        assert _version(connection) == 3
    finally:
        connection.close()


def test_wrong_fence_keeps_the_row_then_correct_fence_advances(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _leased_node())
    connection = open_project_writer(path)
    try:
        before = _row(connection)
        stale = replace(_leased_node(), status=NodeStatus.DONE, fence=4)
        assert save_if_version(connection, _PROJECT, stale, 2) == 0
        assert _row(connection) == before
        assert _version(connection) == 2

        current = replace(_leased_node(), status=NodeStatus.DONE, fence=5)
        assert save_if_version(connection, _PROJECT, current, 2) == 1
        assert _version(connection) == 3
        assert _status(connection) == NodeStatus.DONE
        loaded = _load(path)
        assert loaded.version == 3
        assert loaded.fence == 5
        assert loaded.lease_boot_id == "boot-d19"
    finally:
        connection.close()


def test_expected_fence_override_binds_the_previous_fence(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _leased_node())
    connection = open_project_writer(path)
    try:
        claimed = replace(_leased_node(), status=NodeStatus.IN_PROGRESS, fence=6)
        assert save_if_version(connection, _PROJECT, claimed, 2, expected_fence=5) == 1
        assert _version(connection) == 3
        assert _fence(connection) == 5
    finally:
        connection.close()


def test_transition_without_lease_has_no_fence_predicate(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _node())
    connection = open_project_writer(path)
    try:
        released = replace(_node(), status=NodeStatus.DONE, lease_id=None, fence=999)
        assert save_if_version(connection, _PROJECT, released, 2) == 1
        assert _version(connection) == 3
        assert _status(connection) == NodeStatus.DONE
    finally:
        connection.close()


def test_foreign_project_is_a_scope_violation(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _node())
    connection = open_project_writer(path)
    try:
        before = _row(connection)
        with pytest.raises(AconsoleError) as caught:
            _ = save_if_version(connection, _OTHER_PROJECT, _node(), 2)
        assert caught.value.code is ErrorCode.SCOPE_VIOLATION
        assert _row(connection) == before
    finally:
        connection.close()


def test_typed_conflict_rolls_back_a_stale_write(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _seed(path, _leased_node())
    connection = open_project_writer(path)
    try:
        before = _row(connection)
        stale = replace(_leased_node(), status=NodeStatus.DONE, fence=4)
        with pytest.raises(AconsoleError) as caught:
            _ = save_if_version_or_conflict(connection, _PROJECT, stale, 2)
        assert caught.value.code is ErrorCode.NODE_VERSION_CONFLICT
        assert "fence mismatch" in caught.value.message
        assert _row(connection) == before

        with pytest.raises(AconsoleError) as version_conflict:
            _ = save_if_version_or_conflict(connection, _PROJECT, _node(), 1)
        assert version_conflict.value.code is ErrorCode.NODE_VERSION_CONFLICT
        assert version_conflict.value.details["current_version"] == 2

        assert save_if_version_or_conflict(connection, _PROJECT, _leased_node(), 2) == 1
        with pytest.raises(AconsoleError):
            _ = save_if_version_or_conflict(connection, _PROJECT, _leased_node(), 2)
        assert _version(connection) == 3
    finally:
        connection.close()


def _node() -> PlanNode:
    return PlanNode(
        node_id=_NODE,
        plan_id=_PLAN,
        node_key="L1-D19",
        level=1,
        paths=("src/n.py",),
        title="D19 node",
        status=NodeStatus.PENDING,
        version=2,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _leased_node() -> PlanNode:
    return replace(
        _node(),
        status=NodeStatus.IN_PROGRESS,
        lease_id="lease-d19",
        fence=5,
        lease_tab_id="tab-d19",
        lease_expires_at=1_700_000_900.0,
        lease_boot_id="boot-d19",
    )


def _graph(node: PlanNode) -> PlanAggregate:
    topology = PlanTopology(
        plan_id=_PLAN,
        title="D19 graph",
        phase=TopologyPhase.FROZEN,
        baseline_nodes=1,
        contract_sha256="c" * 64,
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


def _seed(path: Path, node: PlanNode) -> None:
    connection = open_project_writer(path)
    try:
        connection.execute("BEGIN IMMEDIATE").close()
        try:
            save_plan(connection, _graph(node))
        except BaseException:
            connection.execute("ROLLBACK").close()
            raise
        connection.execute("COMMIT").close()
    finally:
        connection.close()


def _load(path: Path) -> PlanNode:
    reader = open_project_reader(path)
    try:
        plan = PlanRepository(reader).load(_PROJECT, _PLAN)
    finally:
        reader.close()
    assert plan is not None
    return plan.nodes[0]


def _row(connection: sqlite3.Connection) -> tuple[object, ...]:
    cursor = connection.execute("SELECT * FROM plan_nodes WHERE node_id = ?", (_NODE,))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    assert is_row(raw)
    return raw


def _version(connection: sqlite3.Connection) -> int:
    value = _cell(connection, "SELECT version FROM plan_nodes WHERE node_id = ?")
    assert isinstance(value, int)
    return value


def _fence(connection: sqlite3.Connection) -> int:
    value = _cell(connection, "SELECT fence FROM plan_nodes WHERE node_id = ?")
    assert isinstance(value, int)
    return value


def _status(connection: sqlite3.Connection) -> NodeStatus:
    value = _cell(connection, "SELECT status FROM plan_nodes WHERE node_id = ?")
    assert isinstance(value, str)
    return NodeStatus(value)


def _cell(connection: sqlite3.Connection, sql: str) -> object:
    cursor = connection.execute(sql, (_NODE,))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    assert is_row(raw)
    assert len(raw) == 1
    return raw[0]


def _state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path
