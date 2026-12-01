"""Expand a changed symbol through reverse code edges up to three hops.

The code index stores every edge from the consumer to its dependency. A blast
radius walks the opposite direction: a changed declaration affects the files
and symbols that import, call, or inherit it. ``ReadBlastRadius`` therefore
depends on a :class:`ParentIndex` port that returns the direct consumers of a
bounded symbol set; the concrete SQLite adapter belongs to infrastructure.

The walk is a layer-by-layer BFS. Seeds form depth zero. A symbol is marked
visited before it enters the next layer, so a cycle cannot re-enqueue a seed
or an already discovered vertex. Each layer is sorted by stable symbol ID, so
the same index produces the same slice regardless of row order. With the
default ``max_hops=3`` the search expands depths 0, 1, and 2 and never reads
parents of depth three, which keeps the fourth hop out of the result.
"""

from __future__ import annotations

from typing import NoReturn, final

from application.use_cases.read_blast_radius_dto import BlastSlice, SymbolId
from application.use_cases.read_blast_radius_protocol import ParentIndex
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_MIN_HOPS = 1
_MAX_HOPS = 3


@final
class ReadBlastRadius:
    """Walk reverse edges from the changed symbols, layer by layer."""

    def __init__(self, parents: ParentIndex) -> None:
        self._parents: ParentIndex = parents

    def read(
        self,
        project_id: str,
        seeds: tuple[SymbolId, ...],
        max_hops: int = _MAX_HOPS,
    ) -> BlastSlice:
        """Return the affected symbols within ``max_hops`` reverse hops."""
        project = _validated_project_id(project_id)
        hops = _validated_max_hops(max_hops)
        initial = _validated_seeds(seeds)
        if not initial:
            return BlastSlice(project_id=project, layers=(), max_hops=hops)

        visited: set[SymbolId] = set(initial)
        layers: list[tuple[SymbolId, ...]] = [initial]
        frontier: tuple[SymbolId, ...] = initial

        for _ in range(hops):
            candidates: set[SymbolId] = set()
            for raw in self._parents.parents(project, frontier):
                symbol = _validated_symbol(raw)
                if symbol not in visited:
                    candidates.add(symbol)
            if not candidates:
                break
            layer = tuple(sorted(candidates))
            visited.update(layer)
            layers.append(layer)
            frontier = layer

        return BlastSlice(project_id=project, layers=tuple(layers), max_hops=hops)


def read(
    project_id: str,
    seeds: tuple[SymbolId, ...],
    max_hops: int = _MAX_HOPS,
    *,
    parents: ParentIndex,
) -> BlastSlice:
    """Module-level form of :meth:`ReadBlastRadius.read`.

    The reverse-edge port is a keyword-only dependency so the algorithm stays
    independent of a concrete database while the positional contract remains
    ``read(project_id, seeds, max_hops)``.
    """
    return ReadBlastRadius(parents).read(project_id, seeds, max_hops)


def _validated_project_id(project_id: str) -> str:
    raw = _as_object(project_id)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("project_id must be a non-empty string", field="project_id")
    return raw


def _validated_max_hops(max_hops: int) -> int:
    raw = _as_object(max_hops)
    if not isinstance(raw, int) or isinstance(raw, bool) or not _MIN_HOPS <= raw <= _MAX_HOPS:
        _invalid(
            f"max_hops must be an integer between {_MIN_HOPS} and {_MAX_HOPS}",
            field="max_hops",
        )
    return raw


def _validated_seeds(seeds: tuple[SymbolId, ...]) -> tuple[SymbolId, ...]:
    seen: set[SymbolId] = set()
    for value in seeds:
        seen.add(_validated_symbol(value))
    return tuple(sorted(seen))


def _validated_symbol(value: object) -> SymbolId:
    if not isinstance(value, str) or not value or "\x00" in value:
        _invalid("symbol ids must be non-empty strings", field="symbol_id")
    return value


def _as_object(value: object) -> object:
    """Keep runtime checks useful without a typing-only cast."""
    return value


def _invalid(message: str, *, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"field": field},
    )


__all__ = [
    "BlastSlice",
    "ParentIndex",
    "ReadBlastRadius",
    "SymbolId",
    "read",
]
