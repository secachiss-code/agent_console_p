from __future__ import annotations

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import ActorRole, TopologyPhase
from domain.policies.gate_profile_spec import GateProfileSpec

_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
).as_mapping()


def _items(count: int) -> tuple[FreezeContractItem, ...]:
    root = FreezeContractItem("root", 0, ("src",), gate_profile=_GATE)
    leaves = tuple(
        FreezeContractItem(f"n{index}", 1, (f"src/n{index}.py",), parent_paths=("src",))
        for index in range(count)
    )
    return (root, *leaves)


def test_freeze_hashes_contract_and_is_idempotent() -> None:
    plan = PlanTopology("pln_1", "demo")
    items = _items(1)
    plan.freeze(ActorRole.HUMAN, items, ())
    assert plan.phase == TopologyPhase.FROZEN
    assert plan.contract_sha256 is not None
    assert plan.gates_sha256 is not None
    digest = plan.contract_sha256
    plan.freeze(ActorRole.HUMAN, items, ())
    assert plan.contract_sha256 == digest


def test_agent_cannot_freeze_or_grow() -> None:
    plan = PlanTopology("pln_1", "demo")
    with pytest.raises(AconsoleError) as caught:
        plan.freeze(ActorRole.AGENT, _items(1), ())
    assert caught.value.code == ErrorCode.ROLE_FORBIDDEN


def test_cycle_and_duplicate_keys_are_rejected() -> None:
    plan = PlanTopology("pln_1", "demo")
    with pytest.raises(AconsoleError) as caught:
        plan.freeze(
            ActorRole.HUMAN,
            (FreezeContractItem("root", 0, ("src",), gate_profile=_GATE),) * 2,
            (),
        )
    assert caught.value.code == ErrorCode.INVALID_PARAMS
    with pytest.raises(AconsoleError) as cycled:
        plan.freeze(
            ActorRole.HUMAN,
            (
                FreezeContractItem("a", 0, ("src/a",), gate_profile=_GATE),
                FreezeContractItem("b", 0, ("src/b",), gate_profile=_GATE),
            ),
            (("a", "b"), ("b", "a")),
        )
    assert cycled.value.code == ErrorCode.PLAN_CYCLE


def test_growth_cap_ignores_replacements() -> None:
    plan = PlanTopology("pln_1", "demo")
    plan.freeze(ActorRole.HUMAN, _items(9), ())
    assert plan.baseline_nodes == 10
    plan.register_manual_addition(ActorRole.HUMAN, 2)
    assert plan.gross_added == 2
    with pytest.raises(AconsoleError) as caught:
        plan.register_manual_addition(ActorRole.HUMAN, 1)
    assert caught.value.code == ErrorCode.PLAN_FROZEN
    plan.register_manual_addition(ActorRole.HUMAN, 5, is_replacement=True)
    assert plan.gross_added == 2
    plan.complete()
    assert plan.phase == TopologyPhase.COMPLETED
