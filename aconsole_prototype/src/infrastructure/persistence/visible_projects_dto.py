"""Projects of the switcher and what their saved databases answered."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class VisibleProject:
    project_id: str
    name: str
    root: str
    state_path: Path | None


@dataclass(frozen=True, slots=True)
class MissingProject:
    """A project left out of a combined answer, and why."""

    project_id: str
    name: str
    root: str
    reason: str
