"""The committed concept revision returned by the K01 save."""

from __future__ import annotations

from dataclasses import dataclass

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_source import SourceLike


@dataclass(frozen=True, slots=True)
class ConceptRevision:
    """A committed, immutable revision returned by ``SaveConceptRevision``."""

    revision_id: str
    project_id: str
    concept_slug: str
    revision_num: int
    body: ConceptBody
    created_at_epoch_ms: int

    @property
    def slug(self) -> str:
        """Schema-facing alias used by callers and the concept-vault contour."""
        return self.concept_slug

    @property
    def revision(self) -> int:
        """Short alias for the revision number."""
        return self.revision_num

    @property
    def title(self) -> str:
        return self.body.title

    @property
    def summary(self) -> str:
        return self.body.summary

    @property
    def markdown_content(self) -> str:
        return self.body.markdown_content

    @property
    def sources(self) -> tuple[SourceLike, ...]:
        return self.body.sources

    @property
    def research_mode(self) -> str:
        return self.body.research_mode

    @property
    def author_role(self) -> str:
        return self.body.author_role

    @property
    def status(self) -> str:
        return self.body.status


__all__ = ["ConceptRevision"]
