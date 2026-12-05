"""Value objects exchanged by the H07 atomic node replacement."""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import NodeStatus


@dataclass(frozen=True, slots=True)
class ReplacementReceipt:
    """The committed replacement of one plan node and its rewired edges."""

    plan_id: str
    old_node_id: str
    new_node_id: str
    old_node_key: str
    new_node_key: str
    old_status: NodeStatus
    new_status: NodeStatus
    baseline_nodes: int
    gross_added: int
    growth_limit_ratio: float
    old_attempts_used: int
    new_attempts_used: int
    old_fence: int
    new_fence: int
    edge_pairs: tuple[tuple[str, str], ...]
    replaced_at_epoch_ms: int
    version: int = 0

    @property
    def old_id(self) -> str:
        """Alias for the superseded node id."""
        return self.old_node_id

    @property
    def new_id(self) -> str:
        """Alias for the replacement node id."""
        return self.new_node_id

    @property
    def node_id(self) -> str:
        """The replacement node id, matching the stored plan-node column."""
        return self.new_node_id

    @property
    def replacement_id(self) -> str:
        """Alias for the replacement node id."""
        return self.new_node_id

    @property
    def superseded_node_id(self) -> str:
        """Alias for the node that was marked superseded."""
        return self.old_node_id

    @property
    def node_key(self) -> str:
        """The logical key of the new pending node."""
        return self.new_node_key

    @property
    def status(self) -> NodeStatus:
        """The terminal status of the node this operation retired."""
        return self.old_status

    @property
    def replacement_status(self) -> NodeStatus:
        """The clean status of the replacement node."""
        return self.new_status

    @property
    def edges(self) -> tuple[tuple[str, str], ...]:
        """The committed ``(source_id, target_id)`` pairs."""
        return self.edge_pairs

    @property
    def baseline(self) -> int:
        """The frozen baseline that the replacement did not spend."""
        return self.baseline_nodes

    @property
    def additions(self) -> int:
        """The growth counter that the replacement left untouched."""
        return self.gross_added

    @property
    def max_gross_added(self) -> int:
        """The frozen baseline cap the plan had already consumed."""
        return int(self.baseline_nodes * self.growth_limit_ratio)

    @property
    def released_fence(self) -> int:
        """The advanced fence that revokes the old execution right."""
        return self.old_fence

    @property
    def rewired_edges(self) -> int:
        """The number of committed edges that touch the replacement."""
        return len(self.edge_pairs)


__all__ = ["ReplacementReceipt"]
