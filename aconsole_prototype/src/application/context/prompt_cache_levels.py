"""Stability levels of a step prefix (I11, 0.2.27) and one hash per level."""

from __future__ import annotations

import hashlib

from application.context.token_budget_packer import Section, encode_sections

LEVELS = ("system", "project", "module", "session")
_LEVEL_OF = {
    "system": "system", "tools": "system",
    "direction": "project", "concept": "project", "concept_index": "project",
    "contract": "module", "dependency": "module", "scope": "module",
}


def level_of(section: Section) -> str:
    """The level of a stable section; an unknown kind changes as often as a session."""
    return _LEVEL_OF.get(section.kind, "session")


def level_hashes(ordered: tuple[Section, ...]) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for level in LEVELS:
        own = tuple(sorted((s for s in ordered if level_of(s) == level), key=_canonical))
        if own:
            found.append((level, hashlib.sha256(encode_sections(own)).hexdigest()))
    return tuple(found)


def _canonical(section: Section) -> tuple[str, str, str, int, bool]:
    return (section.kind, section.id, section.body, section.priority, section.mandatory)
