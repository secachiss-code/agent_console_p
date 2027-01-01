"""H10: the growth budget of a frozen plan refuses additions, but not replacements."""

from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, TopologyPhase


def test_h07_replacement_stays_outside_the_growth_budget() -> None:
    topology = PlanTopology(
        "pln_h10",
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
