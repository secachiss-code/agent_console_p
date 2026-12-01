"""Value objects returned by the three-hop blast-radius read."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

type SymbolId = str
"""The stable ``code_symbols.symbol_id`` value."""


@dataclass(frozen=True, slots=True)
class BlastSlice:
    """A deterministic, layered expansion of the changed symbols.

    ``layers[depth]`` holds the sorted symbols first reached at that depth.
    Layer zero is always the deduplicated seed set. Every symbol appears in
    exactly one layer.
    """

    project_id: str
    layers: tuple[tuple[SymbolId, ...], ...]
    max_hops: int

    @property
    def seeds(self) -> tuple[SymbolId, ...]:
        """The changed symbols at depth zero."""
        return self.layers[0] if self.layers else ()

    @property
    def symbols(self) -> tuple[SymbolId, ...]:
        """All reachable symbols, ordered by depth and then by stable ID."""
        return tuple(symbol for layer in self.layers for symbol in layer)

    @property
    def dependents(self) -> tuple[SymbolId, ...]:
        """Every affected symbol except the seeds themselves."""
        return tuple(symbol for layer in self.layers[1:] for symbol in layer)

    def at_depth(self, depth: int) -> tuple[SymbolId, ...]:
        """Return the symbols first reached at ``depth``, or an empty tuple."""
        if 0 <= depth < len(self.layers):
            return self.layers[depth]
        return ()

    def depth_of(self, symbol_id: SymbolId) -> int | None:
        """Return the hop distance of ``symbol_id``, or ``None`` if absent."""
        for depth, layer in enumerate(self.layers):
            if symbol_id in layer:
                return depth
        return None

    def __contains__(self, symbol_id: object) -> bool:
        return any(symbol_id in layer for layer in self.layers)

    def __iter__(self) -> Iterator[SymbolId]:
        return iter(self.symbols)

    def __len__(self) -> int:
        return sum(len(layer) for layer in self.layers)


__all__ = ["BlastSlice", "SymbolId"]
