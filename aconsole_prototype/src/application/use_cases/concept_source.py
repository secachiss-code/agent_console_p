"""One citation kept with a concept revision."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConceptSource:
    """A source label and URL stored in ``concept_revisions.sources_json``."""

    url: str
    title: str = ""


type SourceLike = ConceptSource | str | Mapping[str, str]


__all__ = ["ConceptSource", "SourceLike"]
