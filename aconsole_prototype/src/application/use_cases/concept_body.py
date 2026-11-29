"""The immutable body accepted by the K01 concept revision save."""

from __future__ import annotations

from dataclasses import dataclass

from application.use_cases.concept_source import SourceLike


@dataclass(frozen=True, slots=True)
class ConceptBody:
    """The immutable text and metadata of one concept revision.

    ``markdown`` and ``content`` are input aliases for ``markdown_content``.
    ``mode`` is an input alias for ``research_mode``. Empty optional values
    are normalized to the schema's safe defaults in ``__post_init__``.
    """

    title: str = ""
    summary: str = ""
    markdown_content: str = ""
    sources: tuple[SourceLike, ...] = ()
    research_mode: str = ""
    prompt_used: str | None = None
    verified_commit_oid: str | None = None
    author_role: str = ""
    status: str = ""
    markdown: str = ""
    content: str = ""
    text: str = ""
    body: str = ""
    mode: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))
        if not self.markdown_content:
            fallback = self.markdown or self.content or self.text or self.body
            if fallback:
                object.__setattr__(self, "markdown_content", fallback)
        if not self.research_mode:
            object.__setattr__(self, "research_mode", self.mode or "manual")
        if not self.author_role:
            object.__setattr__(self, "author_role", "human")
        if not self.status:
            object.__setattr__(self, "status", "verified")


__all__ = ["ConceptBody"]
