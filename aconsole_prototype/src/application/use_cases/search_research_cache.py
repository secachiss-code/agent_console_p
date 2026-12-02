"""Return FTS research-cache matches as explicitly similar, never exact.

K11 is the similar half of the two-level research cache. The gateway handed to
:class:`SearchResearchCache` is bound to one confirmed project's read-only
database, so the FTS query is constrained to that project before ``LIMIT``.
The use case additionally drops a hit that still declares a foreign project
id and re-applies the ceiling after ranking.

Every returned row is labelled ``match_kind="similar"``; a similar hit can
never be reported as an exact cache hit. Exact lookup stays in K02
(:mod:`application.use_cases.read_research_cache`). This module performs no
write, so it cannot extend a TTL or create a cache entry.

Ranking is total and deterministic: lower FTS score first, then the stable
``request_hash``. A duplicate hash keeps the better score. An empty query, a
non-positive limit, or a malformed MATCH becomes an :class:`AconsoleError`
instead of a raw driver exception.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import NoReturn, Protocol, cast, final

from application.use_cases.concept_source import SourceLike
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

MAX_RESEARCH_SIMILAR_LIMIT = 100

_DEFAULT_SIMILAR_TTL_SECONDS = 86_400
_ERROR_KIND = "research_cache_search_error"


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project whose similar research rows may be read."""
        ...


@dataclass(frozen=True, slots=True)
class SimilarResearchHit:
    """One FTS match with explicit similar provenance.

    ``request_hash`` is the reference to the stored cache row. ``score`` is the
    FTS ``bm25`` rank, where a lower value is a better match. ``match_kind`` is
    forced to ``"similar"`` in ``__post_init__`` so an adapter cannot return an
    FTS row as an exact cache hit.
    """

    request_hash: str = ""
    query_text: str = ""
    focus_mode: str = "internet"
    response_markdown: str = ""
    sources: tuple[SourceLike, ...] = ()
    score: float = 0.0
    project_id: str = ""
    mode: str = ""
    created_at_epoch_ms: int | None = None
    ttl_seconds: int = _DEFAULT_SIMILAR_TTL_SECONDS
    match_kind: str = "similar"

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))
        object.__setattr__(self, "match_kind", "similar")

    @property
    def ref(self) -> str:
        """Alias for the stored row reference."""
        return self.request_hash

    @property
    def id(self) -> str:
        """Stable tie-breaking identity, equal to the request hash."""
        return self.request_hash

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
        """Absolute expiry for the stored row, or ``None`` without a clock."""
        if self.created_at_epoch_ms is None:
            return None
        return self.created_at_epoch_ms + self.ttl_seconds * 1_000


class ResearchCacheFts(Protocol):
    """A project-bound FTS gateway over the research cache."""

    @property
    def project_id(self) -> str:
        """The project this gateway may return rows for."""
        ...

    def lookup_fts(
        self,
        query: str,
        *,
        limit: int = MAX_RESEARCH_SIMILAR_LIMIT,
    ) -> Iterable[SimilarResearchHit]:
        """Return at most ``limit`` similar rows for ``query``."""
        ...


@final
class SearchResearchCache:
    """Validate one similar-search request, then read the project FTS index.

    The gateway is project-scoped. When it exposes ``project_id``, a mismatch
    with the principal is refused before any SQL runs. Hits that still carry a
    foreign ``project_id`` are discarded defensively.
    """

    def __init__(self, cache: ResearchCacheFts) -> None:
        self._cache: ResearchCacheFts = cache

    def search_similar(
        self,
        principal: Principal,
        query: str,
        limit: int,
    ) -> tuple[SimilarResearchHit, ...]:
        """Return up to ``limit`` (maximum 100) similar hits, never exact."""
        project_id = _validated_project(principal)
        expression = _validated_query(query)
        bounded = _validated_limit(limit)
        _authorize_cache(self._cache, project_id)
        try:
            raw_hits = self._cache.lookup_fts(expression, limit=bounded)
            return _bounded_hits(raw_hits, project_id, bounded)
        except AconsoleError:
            raise
        except Exception as error:  # noqa: BLE001 - the boundary returns a typed error.
            raise _search_failed(project_id) from error

    def execute(
        self,
        principal: Principal,
        query: str,
        limit: int,
    ) -> tuple[SimilarResearchHit, ...]:
        """Command-style alias for callers that use ``execute``."""
        return self.search_similar(principal, query, limit)


def search_similar(
    principal: Principal,
    query: str,
    limit: int,
    *,
    cache: ResearchCacheFts,
) -> tuple[SimilarResearchHit, ...]:
    """Module-level form of :meth:`SearchResearchCache.search_similar`."""
    return SearchResearchCache(cache).search_similar(principal, query, limit)


def _validated_project(principal: object) -> str:
    raw = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("principal must name a confirmed project", field="project_id")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", None)
    if access is not None and project_id not in access:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot read project {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    return project_id


def _authorize_cache(cache: object, project_id: str) -> None:
    raw = getattr(cache, "project_id", None)
    if raw is None:
        return
    if not isinstance(raw, str) or raw != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"research cache for {raw!r} cannot serve {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _validated_query(query: object) -> str:
    if not isinstance(query, str):
        _invalid("query must be a non-empty string", field="query")
    expression = " ".join(query.split())
    if not expression or "\x00" in expression:
        _invalid("query must be a non-empty string", field="query")
    return expression


def _validated_limit(limit: object) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        _invalid("limit must be a positive integer", field="limit")
    return min(limit, MAX_RESEARCH_SIMILAR_LIMIT)


def _bounded_hits(
    raw_hits: Iterable[SimilarResearchHit],
    project_id: str,
    limit: int,
) -> tuple[SimilarResearchHit, ...]:
    best: dict[str, SimilarResearchHit] = {}
    for raw in raw_hits:
        hit = _coerce_hit(raw)
        if hit is None:
            continue
        if hit.project_id and hit.project_id != project_id:
            continue
        current = best.get(hit.request_hash)
        if current is None or _rank_key(hit) < _rank_key(current):
            best[hit.request_hash] = hit
    ordered = sorted(best.values(), key=_rank_key)
    return tuple(ordered[:limit])


def _coerce_hit(raw: object) -> SimilarResearchHit | None:
    if isinstance(raw, SimilarResearchHit):
        return raw if raw.request_hash else None
    request_hash = _text_field(raw, "request_hash") or _text_field(raw, "ref")
    if not request_hash:
        return None
    score = _score_field(raw)
    if score is None:
        return None
    created = _int_field(raw, "created_at_epoch_ms", default=None)
    ttl_value = _int_field(raw, "ttl_seconds", default=_DEFAULT_SIMILAR_TTL_SECONDS)
    ttl = _DEFAULT_SIMILAR_TTL_SECONDS if ttl_value is None else ttl_value
    return SimilarResearchHit(
        request_hash=request_hash,
        query_text=_text_field(raw, "query_text") or _text_field(raw, "text"),
        focus_mode=_text_field(raw, "focus_mode") or _text_field(raw, "focus") or "internet",
        response_markdown=_text_field(raw, "response_markdown")
        or _text_field(raw, "markdown"),
        sources=_sources(_raw_field(raw, "sources")),
        score=score,
        project_id=_text_field(raw, "project_id"),
        mode=_text_field(raw, "mode"),
        created_at_epoch_ms=created,
        ttl_seconds=ttl,
    )


def _raw_field(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        return mapping.get(name)
    return getattr(value, name, None)


def _text_field(value: object, name: str) -> str:
    raw = _raw_field(value, name)
    return raw if isinstance(raw, str) else ""


def _int_field(value: object, name: str, *, default: int | None) -> int | None:
    raw = _raw_field(value, name)
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return default


def _score_field(value: object) -> float | None:
    raw = _raw_field(value, "score")
    if raw is None:
        return 0.0
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return None
    score = float(raw)
    return score if math.isfinite(score) else None


def _sources(value: object) -> tuple[SourceLike, ...]:
    if value is None or isinstance(value, (str, bytes)):
        return ()
    if not isinstance(value, Iterable):
        return ()
    sources: list[SourceLike] = []
    for item in value:
        if isinstance(item, str):
            sources.append(item)
            continue
        if isinstance(item, Mapping):
            mapping = cast("Mapping[object, object]", item)
            mapped = {
                key: text
                for key, text in mapping.items()
                if isinstance(key, str) and isinstance(text, str)
            }
            if mapped:
                sources.append(mapped)
    return tuple(sources)


def _rank_key(hit: SimilarResearchHit) -> tuple[float, str]:
    return (hit.score, hit.request_hash)


def _search_failed(project_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message="Research cache search failed",
        hint="Retry with a valid full-text query",
        details={"kind": _ERROR_KIND, "project_id": project_id},
    )


def _invalid(message: str, *, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": field},
    )


__all__ = [
    "MAX_RESEARCH_SIMILAR_LIMIT",
    "Principal",
    "ResearchCacheFts",
    "SearchResearchCache",
    "SimilarResearchHit",
    "search_similar",
]
