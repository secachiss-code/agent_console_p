"""Accept a manually supplied research result for one existing job.

The provider validates the body and sources before touching project storage.
Inside one project-writer transaction it checks the job scope, appends one K01
concept revision, completes the D22 job, and records the import pointer in
``operation_replays``. A repeat of the same job returns the stored revision and
never appends a second one; a different payload under that job is refused.
"""

from __future__ import annotations

from typing import final

from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.research.manual_research_dto import ResearchResult, SourceRef
from infrastructure.research.manual_research_import import import_manual_result
from infrastructure.research.manual_research_validation import (
    validated_body,
    validated_expected_revision,
    validated_job_id,
    validated_result_slug,
    validated_sources,
)


@final
class ManualResearchProvider:
    """Project-scoped importer for one manually produced research result."""

    def __init__(self, project_id: str, writer: SqliteWriterThread) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer

    async def import_result(
        self,
        job_id: str,
        body: str,
        sources: tuple[SourceRef, ...],
        *,
        slug: str | None = None,
        expected_revision: int | None = None,
    ) -> ResearchResult:
        """Store one manual result and complete its job in a single commit."""
        safe_job_id = validated_job_id(job_id)
        safe_body = validated_body(body)
        safe_sources = validated_sources(sources)
        safe_slug = validated_result_slug(slug)
        safe_expected = validated_expected_revision(expected_revision)
        return await self._writer.submit(
            lambda connection: import_manual_result(
                connection,
                self._project_id,
                safe_job_id,
                safe_body,
                safe_sources,
                safe_slug,
                safe_expected,
            ),
        )


__all__ = ["ManualResearchProvider", "ResearchResult", "SourceRef"]
