"""Read the exact research cache entry for one canonical query key.

K02 is the exact half of the two-level research cache. The key binds the
project scope, the NFC-normalized query text with trimmed/collapsed
whitespace, the research mode, the focus, and any result-shaping parameters.
The digest is SHA-256 over canonical JSON, so two spellings that differ only
in repeated whitespace address the same row while a different mode, focus,
parameter, or project addresses another row.

The use case checks the stored project and the TTL before returning a hit. A
row that is expired, scoped to another project, or addressed under a different
hash is a miss. Similar-text lookup is intentionally left to K11; this module
never falls back to FTS.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping
from dataclasses import replace
from typing import NoReturn, Protocol, final

from application.use_cases.research_cache_dto import CacheHit, ResearchQuery
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

_KEY_VERSION = "research.exact.v1"


class _ExactCacheReader(Protocol):
    """A project-scoped reader addressed by the exact request hash."""

    def read(self, request_hash: str) -> CacheHit | None: ...


def normalized_query_text(text: str) -> str:
    """Return NFC text with surrounding trim and internal whitespace folded."""
    raw = _as_object(text)
    if not isinstance(raw, str):
        _invalid("query text must be a string", field="query_text")
    return " ".join(unicodedata.normalize("NFC", raw).split())


def canonical_query(project_id: str, request: ResearchQuery) -> str:
    """Serialize the exact-key payload as deterministic canonical JSON."""
    project = _validated_project_id(project_id)
    raw = _as_object(request)
    if not isinstance(raw, ResearchQuery):
        _invalid("request must be a ResearchQuery", field="request")
    payload: dict[str, JsonValue] = {
        "focus": normalized_query_text(raw.focus),
        "mode": normalized_query_text(raw.mode),
        "parameters": _parameters(raw),
        "project_id": project,
        "query": normalized_query_text(raw.query_text),
        "version": _KEY_VERSION,
    }
    return JsonSerializer.dumps(payload)


def request_hash(project_id: str, request: ResearchQuery) -> str:
    """Return ``sha256(canonical_query)`` as lowercase hexadecimal."""
    return hashlib.sha256(canonical_query(project_id, request).encode("utf-8")).hexdigest()


@final
class ReadResearchCache:
    """Resolve one exact cache key, then enforce project and TTL checks."""

    def __init__(self, cache: _ExactCacheReader | Mapping[str, CacheHit]) -> None:
        self._cache: _ExactCacheReader | Mapping[str, CacheHit] = cache

    def read_exact(
        self,
        project_id: str,
        request: ResearchQuery,
        now_ms: int,
    ) -> CacheHit | None:
        """Return the unexpired entry for this exact key, else ``None``."""
        project = _validated_project_id(project_id)
        now = _validated_now_ms(now_ms)
        key = request_hash(project, request)
        entry = self._lookup(key)
        if entry is None:
            return None
        if entry.request_hash and entry.request_hash != key:
            return None
        if entry.project_id and entry.project_id != project:
            return None
        if _expired(entry, now):
            return None
        if not entry.mode:
            entry = replace(entry, mode=request.mode)
        if not entry.focus_mode:
            entry = replace(entry, focus_mode=request.focus)
        return entry

    def execute(
        self,
        project_id: str,
        request: ResearchQuery,
        now_ms: int,
    ) -> CacheHit | None:
        """Command-style alias for callers that use ``execute``."""
        return self.read_exact(project_id, request, now_ms)

    def _lookup(self, key: str) -> CacheHit | None:
        if isinstance(self._cache, Mapping):
            return self._cache.get(key)
        return self._cache.read(key)


def _parameters(request: ResearchQuery) -> dict[str, JsonValue]:
    raw = request.parameters
    if raw is None:
        raw = request.params
    if raw is None:
        raw = request.options
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return {str(key): value for key, value in raw.items()}
    return {str(key): value for key, value in raw}


def _expired(entry: CacheHit, now_ms: int) -> bool:
    if entry.created_at_epoch_ms is None:
        return False
    ttl_ms = max(entry.ttl_seconds, 0) * 1_000
    return now_ms - entry.created_at_epoch_ms >= ttl_ms


def _validated_project_id(project_id: str) -> str:
    raw = _as_object(project_id)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("project_id must be a non-empty string", field="project_id")
    return raw


def _validated_now_ms(now_ms: int) -> int:
    raw = _as_object(now_ms)
    if not isinstance(raw, int) or isinstance(raw, bool):
        _invalid("now_ms must be an integer", field="now_ms")
    return raw


def _invalid(message: str, *, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"field": field},
    )


def _as_object(value: object) -> object:
    """Keep runtime checks useful without a typing-only cast."""
    return value


ResearchCache = ReadResearchCache

__all__ = [
    "CacheHit",
    "ReadResearchCache",
    "ResearchCache",
    "ResearchQuery",
    "canonical_query",
    "normalized_query_text",
    "request_hash",
]
