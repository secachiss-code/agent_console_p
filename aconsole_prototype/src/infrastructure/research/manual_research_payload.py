"""Deterministic payload helpers for the K05 manual import.

The digest covers the resolved slug, body, and sources, so a second payload
under the same job is a conflict. The outcome stores only the revision
pointer, never the full body, and the research result carries the validated
input plus that committed pointer.
"""

from __future__ import annotations

import hashlib
import time

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_source import ConceptSource
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import JobStatus
from infrastructure.research.manual_research_dto import ResearchResult, SourceRef

_DIGEST_VERSION = "research.manual_import.v1"


def scope_key(project_id: str) -> str:
    """Canonical replay scope for one project."""
    payload: list[JsonValue] = [project_id]
    return JsonSerializer.dumps(payload)


def result_digest(
    job_id: str,
    body: str,
    sources: tuple[SourceRef, ...],
    slug: str,
) -> str:
    """Hash the accepted manual result as deterministic JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "version": _DIGEST_VERSION,
        "job_id": job_id,
        "slug": slug,
        "body": body,
        "sources": [{"url": source.url, "title": source.title} for source in sources],
    }
    return hashlib.sha256(JsonSerializer.dumps(payload).encode("utf-8")).hexdigest()


def result_outcome(revision: ConceptRevision) -> str:
    """Encode the committed revision pointer stored in the replay row."""
    payload: dict[str, JsonValue] = {
        "slug": revision.concept_slug,
        "revision_id": revision.revision_id,
        "revision_num": revision.revision_num,
    }
    return JsonSerializer.dumps(payload)


def concept_body(body: str, slug: str, sources: tuple[SourceRef, ...]) -> ConceptBody:
    """Build the immutable K01 body from the manual result."""
    return ConceptBody(
        title=slug,
        summary=first_line(body) or slug,
        markdown_content=body,
        sources=tuple(ConceptSource(url=source.url, title=source.title) for source in sources),
        research_mode="manual",
        author_role="human",
        status="verified",
    )


def first_line(body: str) -> str:
    """Use the first non-empty line as a short revision summary."""
    for line in body.splitlines():
        text = line.strip().lstrip("#").strip()
        if text:
            return text[:200]
    return ""


def research_result(
    project_id: str,
    job_id: str,
    job_status: JobStatus,
    revision: ConceptRevision,
    body: str,
    sources: tuple[SourceRef, ...],
    *,
    reused: bool,
) -> ResearchResult:
    """Assemble the public result around the committed revision."""
    return ResearchResult(
        body=body,
        sources=sources,
        project_id=project_id,
        job_id=job_id,
        concept_slug=revision.concept_slug,
        revision_id=revision.revision_id,
        revision_num=revision.revision_num,
        job_status=job_status,
        reused=reused,
    )


def now_ms() -> int:
    return time.time_ns() // 1_000_000


__all__ = [
    "concept_body",
    "first_line",
    "now_ms",
    "research_result",
    "result_digest",
    "result_outcome",
    "scope_key",
]
