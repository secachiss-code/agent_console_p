"""Validated value objects exchanged by the H24 draft save."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DraftNode:
    """One submitted draft node addressed by its stable logical key."""

    key: str
    level: int
    paths: tuple[str, ...]
    title: str | None = None
    description: str | None = None
    parent_key: str | None = None
    invariants: str | None = None
    artifact_paths: tuple[str, ...] = ()
    gate_profile: Mapping[str, Sequence[str]] | None = None

    @property
    def node_key(self) -> str:
        """Compatibility alias used by graph-oriented callers."""
        return self.key

    @property
    def parent_node_key(self) -> str | None:
        """Compatibility alias for the logical parent key."""
        return self.parent_key


@dataclass(frozen=True, slots=True)
class DraftEdge:
    """One submitted dependency edge between two logical node keys."""

    source_key: str
    target_key: str
    kind: str = "blocks"

    @property
    def src_key(self) -> str:
        return self.source_key

    @property
    def dst_key(self) -> str:
        return self.target_key

    @property
    def source(self) -> str:
        return self.source_key

    @property
    def target(self) -> str:
        return self.target_key


@dataclass(frozen=True, slots=True)
class DraftGraph:
    """A complete draft graph submitted for one plan revision."""

    nodes: tuple[DraftNode, ...] = ()
    edges: tuple[DraftEdge, ...] = ()
    title: str | None = None

    @property
    def node_keys(self) -> tuple[str, ...]:
        return tuple(node.key for node in self.nodes)


@dataclass(frozen=True, slots=True)
class DraftReceipt:
    """The committed draft revision and the stable ids it produced."""

    plan_id: str
    request_id: str
    revision: int
    node_ids: tuple[tuple[str, str], ...]
    edges: tuple[tuple[str, str], ...]

    @property
    def node_id_by_key(self) -> dict[str, str]:
        """Return a fresh key-to-id mapping for consumers."""
        return dict(self.node_ids)

    @property
    def nodes(self) -> tuple[tuple[str, str], ...]:
        """Alias for the ordered ``(key, id)`` pairs."""
        return self.node_ids

    @property
    def edge_pairs(self) -> tuple[tuple[str, str], ...]:
        """Alias for the committed ``(source_id, target_id)`` pairs."""
        return self.edges

    def node_id(self, key: str) -> str | None:
        """Return the committed id for one logical node key."""
        return self.node_id_by_key.get(key)


__all__ = ["DraftEdge", "DraftGraph", "DraftNode", "DraftReceipt"]
