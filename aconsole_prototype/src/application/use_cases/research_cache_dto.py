"""Input and result DTOs for the K02 exact research cache.

``ResearchQuery`` keeps the canonical query text plus the mode, focus, and
result-shaping parameters. Input aliases are accepted so the research flow can
pass ``text``/``query``/``prompt`` and ``focus_mode`` without rewriting call
sites. ``CacheHit`` mirrors one committed ``search_cache`` row.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from application.use_cases.concept_source import SourceLike
from core.tools.json_text_parser import JsonValue

_DEFAULT_TTL_SECONDS = 86_400
type ParametersLike = Mapping[str, JsonValue] | tuple[tuple[str, JsonValue], ...] | None


@dataclass(frozen=True, slots=True)
class ResearchQuery:
    """One research query with input aliases used by the research flow."""

    query_text: str = ""
    mode: str = ""
    focus: str = ""
    parameters: ParametersLike = None
    text: str = ""
    query: str = ""
    prompt: str = ""
    focus_mode: str = ""
    params: ParametersLike = None
    options: ParametersLike = None

    def __post_init__(self) -> None:
        if not self.query_text:
            object.__setattr__(
                self,
                "query_text",
                self.text or self.query or self.prompt,
            )
        if not self.mode:
            object.__setattr__(self, "mode", "manual")
        if not self.focus:
            object.__setattr__(self, "focus", self.focus_mode or "internet")


@dataclass(frozen=True, slots=True)
class CacheHit:
    """One committed ``search_cache`` row returned by an exact lookup."""

    request_hash: str = ""
    project_id: str = ""
    query_text: str = ""
    focus_mode: str = "internet"
    response_markdown: str = ""
    sources: tuple[SourceLike, ...] = ()
    created_at_epoch_ms: int | None = None
    ttl_seconds: int = _DEFAULT_TTL_SECONDS
    mode: str = ""
    match_kind: str = "exact"
    markdown: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))
        if not self.response_markdown:
            object.__setattr__(self, "response_markdown", self.markdown)

    @property
    def text(self) -> str:
        """Alias for the stored query text."""
        return self.query_text

    @property
    def query(self) -> str:
        """Alias for the stored query text."""
        return self.query_text

    @property
    def focus(self) -> str:
        """Alias for the stored focus mode."""
        return self.focus_mode

    @property
    def expires_at_epoch_ms(self) -> int | None:
        """Absolute expiry for this row, or ``None`` when no clock is stored."""
        if self.created_at_epoch_ms is None:
            return None
        return self.created_at_epoch_ms + self.ttl_seconds * 1_000


__all__ = ["CacheHit", "ParametersLike", "ResearchQuery"]
