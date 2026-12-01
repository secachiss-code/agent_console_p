"""Ports for the K04 single research job.

The use case owns validation, redaction, and digest construction. The writer
port only performs the atomic replay lookup plus queued-job insert. The worker
port is called after that commit and is responsible for the D22 claim. The
diagnostic port receives counters only, never export text or secret values.
"""

from __future__ import annotations

from collections.abc import Set
from typing import Protocol

from application.use_cases.submit_research_dto import (
    JobRef,
    ResearchTask,
    SubmissionDiagnostics,
)


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project allowed to own the research job."""
        ...


class ProjectAccess(Protocol):
    """Verified project ids, when the principal exposes an access set."""

    @property
    def project_ids(self) -> Set[str]:
        """Projects included in the authenticated access context."""
        ...


class ResearchJobUnitOfWork(Protocol):
    """A project-scoped writer that inserts one queued job per request id."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def create_once(
        self,
        project_id: str,
        request_id: str,
        digest: str,
    ) -> JobRef:
        """Return the existing job for the digest, or insert one queued row."""
        ...


class ResearchWorker(Protocol):
    """Start the post-commit worker for one freshly created job."""

    async def enqueue(self, task: ResearchTask) -> None:
        """Wake the worker for ``task``; the worker uses D22 to claim it."""
        ...


class DiagnosticsSink(Protocol):
    """Receive only redaction counters and identifiers."""

    def record(self, event: SubmissionDiagnostics) -> None:
        """Record one safe submit diagnostic."""
        ...


__all__ = [
    "DiagnosticsSink",
    "Principal",
    "ProjectAccess",
    "ResearchJobUnitOfWork",
    "ResearchWorker",
]
