"""Imports of the code index as they are saved."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class SavedImport:
    """``hint`` is the path the parser derived from the file alone."""

    symbol_id: str
    path: str
    specifier: str
    hint: str | None
    target: str | None


@dataclass(frozen=True, slots=True)
class SavedLinks:
    """Imports to resolve again and, by language, the files with their modules.

    A module is ``external`` when the file only names it and its body is elsewhere.
    """

    imports: tuple[SavedImport, ...]
    modules: dict[str, dict[str, tuple[tuple[str, bool], ...]]] = field(default_factory=dict)
