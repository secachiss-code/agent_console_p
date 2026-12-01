"""Result DTOs for the K06 research job poll.

The poll exposes only the durable state that a UI or MCP caller needs. Raw
``result_json`` and ``error_json`` never leave the use case: a terminal outcome
is rebuilt from its typed fields and a stored failure becomes a bounded, safe
summary. ``ResearchState`` folds the D22 status dictionary into the three
states the consumer renders: queued, running, and terminal.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobKind, JobStatus


class ResearchState(StrEnum):
    """The coarse state rendered for one research job."""

    QUEUED = "queued"
    RUNNING = "running"
    TERMINAL = "terminal"


@dataclass(frozen=True, slots=True)
class SafeErrorSummary:
    """A bounded failure summary that cannot contain provider secret values."""

    code: str
    message: str | None = None
    retryable: bool = False


@dataclass(frozen=True, slots=True)
class ResearchJobView:
    """The safe projection of one research job for its owning project."""

    job_id: str
    project_id: str
    request_id: str | None
    kind: JobKind
    status: JobStatus
    state: ResearchState
    progress_pct: int
    stage_label: str
    outcome: JobOutcome | None = None
    error: SafeErrorSummary | None = None
    created_at_epoch_ms: int = 0
    updated_at_epoch_ms: int = 0

    @property
    def terminal(self) -> bool:
        """Whether the job has a terminal D22 status."""
        return self.state is ResearchState.TERMINAL

    @property
    def action(self) -> JobOutcome | None:
        """The typed reason when the provider requires a user action."""
        if self.outcome is not None and self.outcome.is_action_required:
            return self.outcome
        return None

    @property
    def action_required(self) -> bool:
        """Whether the job is terminal and waits for the user."""
        return self.action is not None

    @property
    def reason_code(self) -> str | None:
        """The safe reason code of the current outcome or failure."""
        if self.outcome is not None and self.outcome.reason_code:
            return self.outcome.reason_code
        if self.error is not None:
            return self.error.code
        return None

    @property
    def message(self) -> str | None:
        """The safe message of the current outcome or failure."""
        if self.outcome is not None and self.outcome.message:
            return self.outcome.message
        if self.error is not None:
            return self.error.message
        return None


__all__ = [
    "ResearchJobView",
    "ResearchState",
    "SafeErrorSummary",
]
