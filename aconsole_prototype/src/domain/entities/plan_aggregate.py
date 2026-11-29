from __future__ import annotations

from dataclasses import dataclass

from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology


@dataclass(slots=True)
class PlanAggregate:
    """A frozen plan graph restored from one project state database."""

    topology: PlanTopology
    nodes: tuple[PlanNode, ...]
    edges: tuple[PlanEdge, ...]
    project_id: str = ""
    frozen_at_epoch_ms: int | None = None
    created_at_epoch_ms: int = 0
    updated_at_epoch_ms: int = 0

    @property
    def plan_id(self) -> str:
        return self.topology.plan_id

    @property
    def nodes_by_id(self) -> dict[str, PlanNode]:
        return {node.node_id: node for node in self.nodes}

    @property
    def nodes_by_key(self) -> dict[str, PlanNode]:
        return {node.node_key: node for node in self.nodes}

    @property
    def parents(self) -> dict[str, str | None]:
        return {node.node_id: node.parent_node_id for node in self.nodes}

    def node(self, node_key: str) -> PlanNode | None:
        """Return the node with a stable logical key, not its database id."""
        return self.nodes_by_key.get(node_key)

    def by_key(self, node_key: str) -> PlanNode | None:
        return self.nodes_by_key.get(node_key)

    def by_id(self, node_id: str) -> PlanNode | None:
        return self.nodes_by_id.get(node_id)
