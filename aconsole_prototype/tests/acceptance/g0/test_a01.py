from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from domain.graph.graph_algorithms import GraphAlgorithms


def test_unknown_edge_is_rejected() -> None:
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
