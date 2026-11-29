from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PlanEdge:
    """One directed edge between two stable plan node ids."""

    src_node_id: str
    dst_node_id: str
    kind: str = "blocks"

    @property
    def source_id(self) -> str:
        return self.src_node_id

    @property
    def target_id(self) -> str:
        return self.dst_node_id

    @property
    def source_node_id(self) -> str:
        return self.src_node_id

    @property
    def target_node_id(self) -> str:
        return self.dst_node_id

    @property
    def src(self) -> str:
        return self.src_node_id

    @property
    def dst(self) -> str:
        return self.dst_node_id

    @property
    def from_node_id(self) -> str:
        return self.src_node_id

    @property
    def to_node_id(self) -> str:
        return self.dst_node_id
