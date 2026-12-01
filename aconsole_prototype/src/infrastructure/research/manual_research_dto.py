"""Input and result values for the K05 manual research import.

``SourceRef`` is data only: it is validated and stored with the revision, never
fetched or interpreted as a path. ``ResearchResult`` carries the accepted body,
the validated sources, and the committed revision pointer. ``status`` is the
research-facing ``complete`` value while ``job_status`` keeps the D22 value.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.enums.domain_enums import JobStatus


@dataclass(frozen=True, slots=True)
class SourceRef:
    """One citation supplied by a human or an external research result."""

    url: str
    title: str = ""


@dataclass(frozen=True, slots=True)
class ResearchResult:
    """The accepted manual result and its committed revision pointer."""

    body: str
    sources: tuple[SourceRef, ...]
    project_id: str = ""
    job_id: str = ""
    concept_slug: str = ""
    revision_id: str = ""
    revision_num: int = 0
    status: str = "complete"
    job_status: JobStatus = JobStatus.SUCCEEDED
    reused: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))

    @property
    def slug(self) -> str:
        """Short alias used by concept readers."""
        return self.concept_slug

    @property
    def revision(self) -> int:
        """Short alias for the committed revision number."""
        return self.revision_num


__all__ = ["ResearchResult", "SourceRef"]
