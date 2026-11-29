"""One durable async job as returned by the D22 repository."""

from __future__ import annotations

from dataclasses import dataclass

from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobKind, JobOutcomeKind, JobStatus


@dataclass(frozen=True, slots=True)
class Job:
    """A row of ``async_jobs`` with the owning project as call context."""

    job_id: str
    kind: JobKind
    ref_id: str | None
    status: JobStatus
    progress_pct: int
    stage_label: str
    result_json: str | None
    error_json: str | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int
    project_id: str = ""

    @property
    def queued(self) -> bool:
        return self.status is JobStatus.QUEUED

    @property
    def running(self) -> bool:
        return self.status is JobStatus.RUNNING

    @property
    def terminal(self) -> bool:
        return self.status in {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}

    @property
    def outcome(self) -> JobOutcome | None:
        if self.result_json is None:
            return None
        return JobOutcome.from_json(self.result_json)


__all__ = ["Job", "JobOutcome", "JobOutcomeKind"]
