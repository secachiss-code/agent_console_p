"""Input of one explicit E3 diagnostic command.

The request names the already confirmed project, the verified profile, and the
analysis worktree. A snapshot read or a normal project query never builds this
value, so neither can start the diagnostic contour.
"""

from __future__ import annotations

from dataclasses import dataclass

from application.interfaces.outbound.analysis_target import AnalysisTarget
from application.interfaces.outbound.ci_profile_runner_protocol import VerifiedCiProfile


@dataclass(frozen=True, slots=True)
class DiagnosticRequest:
    """One project-scoped profile command handed to the E3 lifecycle."""

    project_id: str
    profile: VerifiedCiProfile
    target: AnalysisTarget


__all__ = ["DiagnosticRequest"]
