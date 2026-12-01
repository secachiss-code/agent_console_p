"""Outbound port for reading reverse code edges of a changed symbol."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from application.use_cases.read_blast_radius_dto import SymbolId


class ParentIndex(Protocol):
    """The project-scoped reverse-edge reader used by the blast radius.

    ``parents`` returns the direct consumers of any symbol in ``symbol_ids``.
    Implementations must not cross the project boundary and should return a
    bounded set of stable symbol IDs.
    """

    def parents(
        self,
        project_id: str,
        symbol_ids: tuple[SymbolId, ...],
    ) -> Iterable[SymbolId]:
        """Return direct consumers (reverse edges) of the supplied symbols."""
        ...


__all__ = ["ParentIndex"]
