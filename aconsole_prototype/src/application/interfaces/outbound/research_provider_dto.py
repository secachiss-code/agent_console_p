"""Value types for the K08 provider adapter.

``ResearchAnswer`` is the validated 2xx payload. ``ProviderOutcome`` folds an
HTTP exchange into the same three outcomes the job table understands:
``complete``, ``action_required``, and ``retryable_failure``. The D22 status is
not widened: complete maps to ``succeeded`` and both failures map to ``failed``.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobOutcomeKind, JobStatus


@dataclass(frozen=True, slots=True)
class ProviderSource:
    """One citation returned by the remote research provider."""

    url: str
    title: str = ""


@dataclass(frozen=True, slots=True)
class ResearchAnswer:
    """The validated result body and citations from a 2xx response."""

    body: str
    sources: tuple[ProviderSource, ...] = ()
    provider_id: str = ""
    request_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))

    @property
    def text(self) -> str:
        """Alias used by readers that call the result text ``text``."""
        return self.body


@dataclass(frozen=True, slots=True)
class ProviderOutcome:
    """One provider result already mapped to the job outcome vocabulary."""

    kind: JobOutcomeKind
    reason_code: str | None = None
    message: str | None = None
    answer: ResearchAnswer | None = None
    attempts: int = 1

    @classmethod
    def complete(
        cls,
        answer: ResearchAnswer | None = None,
        *,
        result: ResearchAnswer | None = None,
        attempts: int = 1,
    ) -> ProviderOutcome:
        """Return a successful result; ``result`` is accepted as an alias."""
        return cls(
            JobOutcomeKind.COMPLETE,
            answer=answer if answer is not None else result,
            attempts=attempts,
        )

    @classmethod
    def action_required(
        cls,
        reason_code: str = "provider_action_required",
        message: str | None = None,
        *,
        answer: ResearchAnswer | None = None,
        attempts: int = 1,
    ) -> ProviderOutcome:
        """Return the terminal state that asks the user to restore access."""
        return cls(
            JobOutcomeKind.ACTION_REQUIRED,
            reason_code=reason_code,
            message=message,
            answer=answer,
            attempts=attempts,
        )

    @classmethod
    def retryable_failure(
        cls,
        reason_code: str = "provider_unavailable",
        message: str | None = None,
        *,
        answer: ResearchAnswer | None = None,
        attempts: int = 1,
    ) -> ProviderOutcome:
        """Return a bounded failure that a later job run may retry."""
        return cls(
            JobOutcomeKind.RETRYABLE_FAILURE,
            reason_code=reason_code,
            message=message,
            answer=answer,
            attempts=attempts,
        )

    @property
    def status(self) -> JobStatus:
        """The D22 status this outcome writes to ``async_jobs``."""
        return self.terminal_status

    @property
    def terminal_status(self) -> JobStatus:
        """Complete becomes succeeded; both failure kinds become failed."""
        if self.kind is JobOutcomeKind.COMPLETE:
            return JobStatus.SUCCEEDED
        return JobStatus.FAILED

    @property
    def job_status(self) -> JobStatus:
        """Alias emphasizing the job-table mapping."""
        return self.terminal_status

    @property
    def result(self) -> ResearchAnswer | None:
        """Alias for callers that name the complete payload ``result``."""
        return self.answer

    @property
    def is_complete(self) -> bool:
        return self.kind is JobOutcomeKind.COMPLETE

    @property
    def is_action_required(self) -> bool:
        return self.kind is JobOutcomeKind.ACTION_REQUIRED

    @property
    def retryable(self) -> bool:
        return self.kind is JobOutcomeKind.RETRYABLE_FAILURE

    def to_job_outcome(self) -> JobOutcome:
        """Project the outcome into the entity stored in ``result_json``."""
        return JobOutcome(
            kind=self.kind,
            reason_code=self.reason_code,
            message=self.message,
        )


__all__ = [
    "JobOutcome",
    "JobOutcomeKind",
    "JobStatus",
    "ProviderOutcome",
    "ProviderSource",
    "ResearchAnswer",
]
