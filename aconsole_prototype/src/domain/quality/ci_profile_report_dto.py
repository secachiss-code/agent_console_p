"""Stage report I18 hands to B04, T12, and W14.

Each stage keeps its name, a status, the exit code when the command
finished, the bounded diagnostic output, and normalized findings.
``timeout`` is its own status so a deadline is not a failed command.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from domain.quality.actionable_finding import ActionableFinding


class CiRunStatus(StrEnum):
    """Outcome of one stage or of the whole profile."""

    PASSED = "passed"
    FAILED = "failed"
    TIMED_OUT = "timeout"


@dataclass(frozen=True, slots=True)
class CiStageResult:
    """One stage in profile order. ``exit_code`` is absent on timeout."""

    name: str
    status: CiRunStatus
    exit_code: int | None
    output: str
    findings: tuple[ActionableFinding, ...]


@dataclass(frozen=True, slots=True)
class CiProfileReport:
    """Profile outcome plus every stage the runner actually started."""

    status: CiRunStatus
    stages: tuple[CiStageResult, ...]


def profile_status(stages: Sequence[CiStageResult]) -> CiRunStatus:
    """Timeout outranks a non-zero exit. An empty run passed."""
    if any(stage.status is CiRunStatus.TIMED_OUT for stage in stages):
        return CiRunStatus.TIMED_OUT
    if any(stage.status is CiRunStatus.FAILED for stage in stages):
        return CiRunStatus.FAILED
    return CiRunStatus.PASSED
