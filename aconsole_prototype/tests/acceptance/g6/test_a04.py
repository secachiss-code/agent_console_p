from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.graph.graph_algorithms import GraphAlgorithms


def test_duplicate_node_id_is_rejected_before_traversal() -> None:
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(("a", "a"), ())
    error = caught.value
    assert isinstance(error, AconsoleError)
    assert error.category == ErrorCategory.VALIDATION
    assert error.code == ErrorCode.INVALID_PARAMS
    assert error.details["duplicate"] == "a"
    assert "a" in error.message


def test_unique_ids_without_edges_pass() -> None:
    GraphAlgorithms.validate_acyclic_tarjan(("a", "b"), ())


def test_short_cycle_still_reports_plan_cycle() -> None:
    with pytest.raises(AconsoleError) as caught:
        GraphAlgorithms.validate_acyclic_tarjan(("a", "b"), (("a", "b"), ("b", "a")))
    assert caught.value.code == ErrorCode.PLAN_CYCLE
    assert caught.value.details["cycle"] == ("a", "b", "a")
