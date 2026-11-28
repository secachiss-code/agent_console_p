from __future__ import annotations

import pytest

from contracts.command_dto import FreezeItemParams, FreezeParams
from contracts.rpc_catalog import RpcCatalog
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, TopologyPhase
from domain.graph.graph_algorithms import GraphAlgorithms


class _RecordingWritePort:
    """Test write port. commit runs only after freeze returns."""

    def __init__(self) -> None:
        self.commits: list[str] = []

    def commit(self) -> None:
        self.commits.append("commit")


def _freeze(plan: PlanTopology, params: FreezeParams, writer: _RecordingWritePort) -> None:
    plan.freeze(
        ActorRole.HUMAN,
        tuple(
            FreezeContractItem(item.node_key, item.level, item.paths, item.parent_paths)
            for item in params.items
        ),
        params.edges,
    )
    writer.commit()


def test_g0_baseline() -> None:
    dead_method = next(name for name in RpcCatalog.DEAD if name == "git/operation")
    assert dead_method not in RpcCatalog.LIVE
    RpcCatalog.assert_clean()

    nodes = ["a", "b"]
    edges = [("a", "x")]
    nodes_before = list(nodes)
    edges_before = list(edges)
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(nodes, edges)
    assert nodes == nodes_before
    assert edges == edges_before
    error = caught.value
    assert isinstance(error, AconsoleError)
    assert error.category == ErrorCategory.VALIDATION
    assert error.code == ErrorCode.INVALID_PARAMS
    assert error.details["unknown"] == ("x",)
    assert "x" in error.message

    params = FreezeParams(
        plan_id="pln_g0",
        items=(
            FreezeItemParams(node_key="a", level=0, paths=("src/a",)),
            FreezeItemParams(node_key="b", level=0, paths=("src/b",)),
        ),
        edges=(("a", "x"),),
    )
    plan = PlanTopology(params.plan_id, "g0")
    before = (
        plan.phase,
        plan.baseline_nodes,
        plan.gross_added,
        plan.contract_sha256,
        plan.gates_sha256,
    )
    writer = _RecordingWritePort()
    with pytest.raises(AconsoleError) as frozen:
        _freeze(plan, params, writer)
    assert writer.commits == []
    assert frozen.value.code == ErrorCode.INVALID_PARAMS
    assert frozen.value.details["unknown"] == ("x",)
    assert plan.phase == TopologyPhase.DRAFT
    assert plan.baseline_nodes == 0
    assert plan.contract_sha256 is None
    assert plan.gates_sha256 is None
    assert (
        plan.phase,
        plan.baseline_nodes,
        plan.gross_added,
        plan.contract_sha256,
        plan.gates_sha256,
    ) == before
