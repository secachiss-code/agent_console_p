"""Ports the E3 lifecycle needs from report composition and project ownership."""

from __future__ import annotations

from typing import Protocol

from application.interfaces.outbound.ci_profile_runner_protocol import ICiProfileRunner


class AnalysisServices(Protocol):
    """The runtime composition entry that builds an I18 analysis runner."""

    def analysis(self) -> ICiProfileRunner:
        """Return a runner bound to the deployment analysis target policy."""
        ...


class ProjectGate(Protocol):
    """The already published E1 contour used to confirm the project."""

    def is_active(self, project_id: str) -> bool:
        """Report whether this project is open for project-scoped commands."""
        ...


__all__ = ["AnalysisServices", "ProjectGate"]
