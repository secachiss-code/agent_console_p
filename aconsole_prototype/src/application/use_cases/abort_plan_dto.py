"""Value objects exchanged by the H16 operator abort."""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import TopologyPhase

type PlanPhase = TopologyPhase


@dataclass(frozen=True, slots=True)
class AbortedPlan:
    """The topology phase and revoked execution rights of one aborted plan."""

    plan_id: str
    project_id: str
    phase: PlanPhase
    cancelled_node_ids: tuple[str, ...]
    abandoned_attempts: int
    aborted_at_epoch_ms: int
    changed: bool = True

    @property
    def audit_count(self) -> int:
        """One post-commit audit is due only for a real phase transition."""
        return 1 if self.changed else 0


__all__ = ["AbortedPlan", "PlanPhase"]
