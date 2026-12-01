"""Value objects exchanged by the H10 frozen-plan extension."""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import TopologyPhase


@dataclass(frozen=True, slots=True)
class AdditionReceipt:
    """The committed growth counter after one manual graph extension."""

    plan_id: str
    phase: TopologyPhase
    baseline_nodes: int
    gross_added: int
    applied_count: int
    growth_limit_ratio: float

    @property
    def max_gross_added(self) -> int:
        """The frozen baseline cap the domain applied to this plan."""
        return int(self.baseline_nodes * self.growth_limit_ratio)

    @property
    def count(self) -> int:
        """Alias for the number of nodes committed by this request."""
        return self.applied_count


__all__ = ["AdditionReceipt"]
