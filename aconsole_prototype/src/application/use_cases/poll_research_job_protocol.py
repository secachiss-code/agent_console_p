"""Ports for the K06 research job poll.

The principal is already narrowed to one active project. The reader is bound
to one project's published read pool and returns a D22 job only for that
project and job id. A reader that receives another project must refuse before
looking the row up, so a foreign id cannot reveal whether the row exists.
"""

from __future__ import annotations

from collections.abc import Awaitable, Set
from typing import Protocol

from domain.entities.job import Job


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project allowed to read the research job."""
        ...


class ProjectAccess(Protocol):
    """Verified project ids, when the principal exposes an access set."""

    @property
    def project_ids(self) -> Set[str]:
        """Projects included in the authenticated access context."""
        ...


class ResearchJobReader(Protocol):
    """A project-scoped reader of one D22 job by its project and id."""

    def read_for_project(
        self,
        project_id: str,
        job_id: str,
    ) -> Job | None | Awaitable[Job | None]:
        """Return the job only when it belongs to ``project_id``."""
        ...


__all__ = [
    "Principal",
    "ProjectAccess",
    "ResearchJobReader",
]
