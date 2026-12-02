"""Deterministic digest and job pointer helpers for the K10 review job."""

from __future__ import annotations

import hashlib

from application.use_cases.submit_research_dto import JobRef
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind

_DIGEST_VERSION = "research.review_diff.v1"


def review_digest(content: str) -> str:
    """Hash the redacted diff and its fixed review mode as canonical JSON."""
    payload: dict[str, JsonValue] = {
        "version": _DIGEST_VERSION,
        "kind": JobKind.REVIEW_DIFF.value,
        "content": content,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def job_ref(job: Job, ref: JobRef) -> JobRef:
    """Return the submitted pointer with the job's latest terminal status."""
    return JobRef(
        job_id=job.job_id,
        project_id=ref.project_id,
        request_id=ref.request_id,
        digest=ref.digest,
        status=job.status.value,
        created=ref.created,
    )


__all__ = ["job_ref", "review_digest"]
