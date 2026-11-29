"""The scoped writer port used by ``SaveConceptRevision``."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision


class ConceptRevisionUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def append_revision(
        self,
        slug: str,
        expected_revision: int,
        body: ConceptBody,
    ) -> ConceptRevision:
        """Write one revision and advance the head atomically.

        ``expected_revision == 0`` creates the slug only when no document
        exists. A positive value updates only when the current head equals it.
        """
        ...


__all__ = ["ConceptRevisionUnitOfWork"]
