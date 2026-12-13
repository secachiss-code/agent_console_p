"""What the registry keeps about one project that occupies a slot of the daemon."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from bootstrap.browser_workspace import BrowserWorkspace


class ProjectPhase(StrEnum):
    """A project without an entry is ``closed``."""

    OPENING = "opening"
    OPEN = "open"
    WARNING = "warning"
    CLOSING = "closing"


@dataclass(slots=True, eq=False)
class ProjectEntry:
    """One generation of an open project. ``epoch`` names it to clients and events."""

    workspace: BrowserWorkspace
    root: Path
    epoch: str
    touched: float
    """Clock of the last action of a person."""
    phase: ProjectPhase = ProjectPhase.OPENING
    closes_at: float | None = None
    """Clock of the end of the warning."""
    closes_at_ms: int | None = None
    """The same moment for people."""
    opening: asyncio.Task[None] | None = None
    closing: asyncio.Task[None] | None = None
    closing_since: float = 0.0
    stage: str = ""
    commands: int = 0
    """Admitted commands that have not returned."""
    work: int = 0
    """Those of them that a person asked for."""

    @property
    def project_id(self) -> str:
        return self.workspace.project_id

    @property
    def admits(self) -> bool:
        return self.phase in (ProjectPhase.OPEN, ProjectPhase.WARNING)


async def _nothing(_project_id: str) -> None:
    return None


@dataclass(frozen=True, slots=True)
class ProjectHooks:
    """What the registry needs from the services shared by all projects."""

    stop_agents: Callable[[str], Awaitable[None]] = field(default=_nothing)
    agents_busy: Callable[[str], bool] = field(default=lambda _project_id: False)
    """A live CLI, its launch or the handling of its exit."""
    revoke: Callable[[str], object] = field(default=lambda _project_id: None)
    """Close the browser connections of the project."""
    changed: Callable[[], object] = field(default=lambda: None)
    """Tell the browser windows to read the project list again."""
