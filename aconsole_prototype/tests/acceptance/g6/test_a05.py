from __future__ import annotations

from collections.abc import Sequence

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

_INVARIANT = "public surface stays stable"
_ARTIFACT = "reports/check.md"


def _l0(
    *,
    invariants: str = _INVARIANT,
    artifact_paths: tuple[str, ...] = (_ARTIFACT,),
) -> FreezeContractItem:
    return FreezeContractItem(
        "root",
        0,
        ("src",),
        invariants=invariants,
        gate_profile=_GATE,
        artifact_paths=artifact_paths,
    )


def _freeze(items: Sequence[FreezeContractItem]) -> PlanTopology:
    plan = PlanTopology("pln_a05", "a05")
    assert plan.phase == TopologyPhase.DRAFT
    plan.freeze(ActorRole.HUMAN, items, ())
    assert plan.phase == TopologyPhase.FROZEN
    return plan


def _second_freeze_ignores_new_input(plan: PlanTopology) -> None:
    contract = plan.contract_sha256
    gates = plan.gates_sha256
    baseline = plan.baseline_nodes
    plan.freeze(
        ActorRole.HUMAN,
        (
            FreezeContractItem(
                "root",
                0,
                (),
                invariants="this text must not be hashed",
                artifact_paths=("reports/ignored.md",),
            ),
        ),
        (("root", "missing"),),
    )
    assert plan.phase == TopologyPhase.FROZEN
    assert plan.baseline_nodes == baseline
    assert plan.contract_sha256 == contract
    assert plan.gates_sha256 == gates


def test_contract_hash_tracks_invariants_and_artifact_paths() -> None:
    base = _freeze((_l0(),))
    changed_invariant = _freeze((_l0(invariants="public surface may change"),))
    changed_artifact = _freeze((_l0(artifact_paths=("reports/other.md",)),))

    assert base.contract_sha256 != changed_invariant.contract_sha256
    assert base.contract_sha256 != changed_artifact.contract_sha256
    assert changed_invariant.contract_sha256 != changed_artifact.contract_sha256
    assert base.gates_sha256 == changed_invariant.gates_sha256 == changed_artifact.gates_sha256
    assert base.gates_sha256 is not None

    _second_freeze_ignores_new_input(base)
    _second_freeze_ignores_new_input(changed_invariant)
    _second_freeze_ignores_new_input(changed_artifact)
