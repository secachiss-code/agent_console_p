"""Ports for the K10 review job.

The use case owns project authorization, scoped diff reading, K03 redaction,
and the review job lifecycle. A diff source is bound to one project and only
reads stored bytes. The job store creates one idempotent ``review_diff`` job
and stores the terminal provider answer as read-only job result data. The
provider is the same asynchronous shape as K08's ``ApiResearchProvider.run``.
"""

from __future__ import annotations

from collections.abc import Set
from typing import Protocol

from application.interfaces.outbound.research_provider_dto import ProviderOutcome
from application.use_cases.submit_research_dto import JobRef, RedactedRequest
from domain.entities.job import Job


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project allowed to own the review job."""
        ...


class ProjectAccess(Protocol):
    """Verified project ids, when the principal exposes an access set."""

    @property
    def project_ids(self) -> Set[str]:
        """Projects included in the authenticated access context."""
        ...


class DiffSource(Protocol):
    """A project-bound source of one stored unified diff."""

    @property
    def project_id(self) -> str:
        """The one project whose diffs may be read."""
        ...

    def read(self, project_id: str, diff_ref: str) -> str:
        """Return bounded UTF-8 diff text, or raise a typed refusal."""
        ...


class ReviewJobStore(Protocol):
    """A project-scoped writer for the ``review_diff`` async job."""

    @property
    def project_id(self) -> str:
        """The project this store may write."""
        ...

    async def submit(
        self,
        project_id: str,
        request_id: str,
        kind: str,
        content: str,
    ) -> JobRef:
        """Return the stored job for the redacted content, or insert one."""
        ...

    async def claim(self, project_id: str, job_id: str) -> Job | None:
        """Move this queued job to running, or return its current row."""
        ...

    async def finish(
        self,
        project_id: str,
        job_id: str,
        outcome: ProviderOutcome,
    ) -> Job | None:
        """Store the provider outcome and answer on the running job."""
        ...

    async def read(self, project_id: str, job_id: str) -> Job | None:
        """Read one job result for the owning project."""
        ...


class ReviewProvider(Protocol):
    """The K08 provider boundary used for one review request."""

    async def run(
        self,
        request: RedactedRequest,
        *,
        deadline: float,
    ) -> ProviderOutcome:
        """Return a complete, action-required, or retryable outcome."""
        ...


__all__ = [
    "DiffSource",
    "Principal",
    "ProjectAccess",
    "ReviewJobStore",
    "ReviewProvider",
]
