"""Save one concept revision through an atomic compare-and-swap.

K01 accepts one editor save for one concept slug. The project, slug, expected
head, and body are checked before any persistence call. The scoped unit of
work then reads the current ``concept_documents.current_revision`` inside the
project writer transaction, compares it with ``expected_revision`` (``0`` means
the slug does not exist yet), writes the immutable ``concept_revisions`` row,
and advances the head. Both writes share the writer's single transaction, so a
lost comparison or a failed head shift leaves no new body behind.

A save that loses the comparison raises ``CONCEPT_REVISION_CONFLICT`` with the
expected and observed revision in ``details``. A slug that belongs to another
project is a scope violation. A path-like slug such as ``../outside`` is
rejected before the unit of work is called.
"""

from __future__ import annotations

from typing import final

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_revision_protocol import ConceptRevisionUnitOfWork
from application.use_cases.concept_revision_validation import (
    invalid,
    project_scope_violation,
    revision_conflict,
    validated_body,
    validated_expected_revision,
    validated_project_id,
    validated_slug,
)
from application.use_cases.concept_source import ConceptSource, SourceLike


@final
class SaveConceptRevision:
    """Validate one save, then let the scoped writer perform the CAS."""

    def __init__(self, uow: ConceptRevisionUnitOfWork) -> None:
        self._uow: ConceptRevisionUnitOfWork = uow

    async def execute(
        self,
        project_id: str,
        slug: str,
        expected_revision: int,
        body: ConceptBody,
    ) -> ConceptRevision:
        """Save ``body`` for ``slug`` only if the head still equals the expected value."""
        project = validated_project_id(project_id)
        safe_slug = validated_slug(slug)
        expected = validated_expected_revision(expected_revision)
        prepared = validated_body(body)

        bound: object = self._uow.project_id if hasattr(self._uow, "project_id") else project
        if bound != project:
            raise project_scope_violation(project, bound)

        return await self._uow.append_revision(safe_slug, expected, prepared)


__all__ = [
    "ConceptBody",
    "ConceptRevision",
    "ConceptRevisionUnitOfWork",
    "ConceptSource",
    "SaveConceptRevision",
    "SourceLike",
    "invalid",
    "project_scope_violation",
    "revision_conflict",
    "validated_body",
    "validated_expected_revision",
    "validated_project_id",
    "validated_slug",
]
