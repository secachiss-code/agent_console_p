"""Return a bounded, deterministic code-index match for the confirmed project.

I23 is the read side of the G7 index. The caller supplies the already-confirmed
principal; only ``principal.project_id`` is searched. The index is a
project-scoped gateway, so a row that belongs to another project can never
displace a row of the requested project before ``LIMIT`` is applied. The use
case additionally drops any hit that still declares a foreign project id and
re-applies the 100-row ceiling after ranking.

Ranking is explicit and total: lower ``bm25`` rank first, then the canonical
project-relative path, then the stable symbol id. A duplicate pair keeps the
better rank. The query text is passed as one MATCH parameter; the adapter owns
the SQL binding. An empty query, a non-positive limit, or a malformed MATCH
becomes an :class:`AconsoleError` instead of a raw driver exception.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import NoReturn, Protocol, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

MAX_CODE_SEARCH_LIMIT = 100

_ERROR_KIND = "code_index_search_error"


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project whose confirmed index may be read."""
        ...


@dataclass(frozen=True, slots=True)
class CodeSearchHit:
    """One bounded match with the fields an MCP consumer needs."""

    path: str
    content_snippet: str = ""
    rank: float = 0.0
    symbol_id: str = ""
    project_id: str = ""


class CodeIndex(Protocol):
    """A project-filtering search gateway over the code index."""

    def search(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = MAX_CODE_SEARCH_LIMIT,
    ) -> Iterable[CodeSearchHit]:
        """Return at most ``limit`` matches from ``project_id`` only."""
        ...


@final
class SearchCodeIndex:
    """Validate one search request, then read the confirmed project index."""

    def __init__(self, index: CodeIndex) -> None:
        self._index: CodeIndex = index

    def search(
        self,
        principal: Principal,
        query: str,
        limit: int,
    ) -> tuple[CodeSearchHit, ...]:
        """Return up to ``limit`` (maximum 100) matches for the principal."""
        project_id = _validated_project(principal)
        expression = _validated_query(query)
        bounded = _validated_limit(limit)
        try:
            raw_hits = self._index.search(project_id, expression, limit=bounded)
            return _bounded_hits(raw_hits, project_id, bounded)
        except AconsoleError:
            raise
        except Exception as error:  # noqa: BLE001 - the boundary returns a typed error.
            raise _search_failed(project_id) from error


def search(
    principal: Principal,
    query: str,
    limit: int,
    *,
    index: CodeIndex,
) -> tuple[CodeSearchHit, ...]:
    """Module-level form of :meth:`SearchCodeIndex.search`."""
    return SearchCodeIndex(index).search(principal, query, limit)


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


def _validated_query(query: object) -> str:
    if not isinstance(query, str):
        _invalid("query must be a non-empty string", field="query")
    expression = query.strip()
    if not expression or "\x00" in expression:
        _invalid("query must be a non-empty string", field="query")
    return expression


def _validated_limit(limit: object) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        _invalid("limit must be a positive integer", field="limit")
    return min(limit, MAX_CODE_SEARCH_LIMIT)


def _bounded_hits(
    raw_hits: Iterable[CodeSearchHit],
    project_id: str,
    limit: int,
) -> tuple[CodeSearchHit, ...]:
    best: dict[tuple[str, str], CodeSearchHit] = {}
    for raw in raw_hits:
        hit = _coerce_hit(raw)
        if hit is None:
            continue
        if hit.project_id and hit.project_id != project_id:
            continue
        key = (hit.path, hit.symbol_id)
        current = best.get(key)
        if current is None or _rank_key(hit) < _rank_key(current):
            best[key] = hit
    ordered = sorted(best.values(), key=_rank_key)
    return tuple(ordered[:limit])


def _coerce_hit(raw: object) -> CodeSearchHit | None:
    if isinstance(raw, CodeSearchHit):
        return raw
    path = getattr(raw, "path", None)
    if not isinstance(path, str) or not path or "\x00" in path:
        return None
    snippet = getattr(raw, "content_snippet", "")
    symbol_id = getattr(raw, "symbol_id", "")
    project_id = getattr(raw, "project_id", "")
    rank = getattr(raw, "rank", 0.0)
    if not isinstance(rank, (int, float)) or isinstance(rank, bool):
        return None
    return CodeSearchHit(
        path=path,
        content_snippet=snippet if isinstance(snippet, str) else "",
        rank=float(rank),
        symbol_id=symbol_id if isinstance(symbol_id, str) else "",
        project_id=project_id if isinstance(project_id, str) else "",
    )


def _rank_key(hit: CodeSearchHit) -> tuple[float, str, str]:
    return (hit.rank, hit.path, hit.symbol_id)


def _search_failed(project_id: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message="Code index search failed",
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
    "CodeIndex",
    "CodeSearchHit",
    "MAX_CODE_SEARCH_LIMIT",
    "Principal",
    "SearchCodeIndex",
    "search",
]
