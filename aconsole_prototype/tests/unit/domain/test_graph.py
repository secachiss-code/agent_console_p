from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.graph.graph_algorithms import GraphAlgorithms


def test_tarjan_reports_the_cycle_path() -> None:
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(("a", "b"), (("a", "b"), ("b", "a")))
    assert caught.value.code == ErrorCode.PLAN_CYCLE
    assert caught.value.details["cycle"] == ("a", "b", "a")


def test_kahn_layers_and_critical_path() -> None:
    keys = ("a", "b", "c")
    edges = (("a", "c"), ("b", "c"))
    assert GraphAlgorithms.compute_layers_kahn(keys, edges) == [["a", "b"], ["c"]]
    priority = GraphAlgorithms.compute_critical_path_priorities(keys, edges, {"a": 2.0})
    assert priority["c"] == 0.0
    assert priority["a"] == round(1 + 0.1 + 0.02, 3)
    assert priority["b"] == round(1 + 0.1, 3)


def test_paths_overlap_is_symmetric() -> None:
    assert GraphAlgorithms.paths_overlap(("src/app",), ("./src/app/main.py",))
    assert not GraphAlgorithms.paths_overlap(("src",), ("docs",))
