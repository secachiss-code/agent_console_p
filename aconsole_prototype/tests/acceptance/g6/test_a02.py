from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.graph.graph_algorithms import GraphAlgorithms


def test_chain_of_5000_then_back_edge() -> None:
    nodes = tuple(f"n{index}" for index in range(5000))
    edges = [(f"n{index}", f"n{index + 1}") for index in range(4999)]
    GraphAlgorithms.validate_acyclic_tarjan(nodes, edges)

    edges.append(("n4999", "n2500"))
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(nodes, edges)

    closed = tuple(f"n{index}" for index in range(2500, 5000)) + ("n2500",)
    assert closed[0] == "n2500"
    assert closed[-1] == "n2500"
    assert caught.value.code == ErrorCode.PLAN_CYCLE
    assert caught.value.details["cycle"] == closed
    linked = set(edges)
    assert all((closed[index], closed[index + 1]) in linked for index in range(len(closed) - 1))


def test_short_cycle_is_a_b_a() -> None:
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(("a", "b"), (("a", "b"), ("b", "a")))
    assert caught.value.code == ErrorCode.PLAN_CYCLE
    assert caught.value.details["cycle"] == ("a", "b", "a")


def test_unknown_vertex_is_rejected() -> None:
    nodes = ["a", "b"]
    edges = [("a", "x")]
    nodes_before = list(nodes)
    edges_before = list(edges)
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(nodes, edges)
    assert caught.value.category == ErrorCategory.VALIDATION
    assert "x" in caught.value.message
    assert nodes == nodes_before
    assert edges == edges_before
