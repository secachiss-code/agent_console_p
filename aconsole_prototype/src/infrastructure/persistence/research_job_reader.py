"""Read one D22 research job through a project's published read pool.

The reader is bound to one project. A call for another project is refused
before the ``async_jobs`` lookup, so the refusal never depends on whether a
foreign row exists. The actual lookup reuses ``poll_job`` and therefore keeps
the same row mapping and status dictionary as the D22 repository.
"""

from __future__ import annotations

from typing import final

from domain.entities.job import Job
from infrastructure.persistence.job_repository import poll_job
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool


@final
class SqliteResearchJobReader:
    """Project-scoped D22 reader over one ``SqliteReadPool``."""

    def __init__(self, project_id: str, reads: SqliteReadPool) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._reads: SqliteReadPool = reads

    @property
    def project_id(self) -> str:
        """The project this reader may return rows for."""
        return self._project_id

    def read_for_project(self, project_id: str, job_id: str) -> Job | None:
        """Return ``job_id`` only when it belongs to this reader's project."""
        if project_id != self._project_id:
            return None
        if not job_id or "\x00" in job_id:
            return None
        with self._reads.connection() as connection:
            return poll_job(connection, self._project_id, job_id)


__all__ = ["SqliteResearchJobReader"]
