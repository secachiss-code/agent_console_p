"""Input checks for the K05 manual research import.

The body is non-empty and bounded. Every source is checked as inert data: a
URL must be an absolute HTTP(S) address without credentials, whitespace, or
control bytes. Nothing here resolves or fetches a link. All refusals happen
before the project writer is called, so a malformed source cannot save a
revision or complete the job.
"""

from __future__ import annotations

from typing import NoReturn, TypeGuard
from urllib.parse import urlsplit

from application.use_cases.concept_revision_validation import validated_slug
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.research.manual_research_dto import SourceRef

_MAX_BODY_BYTES = 256 * 1024
_MAX_SOURCES = 64
_MAX_URL = 2048
_MAX_TITLE = 512
_MAX_JOB_ID = 256


def validated_job_id(job_id: object) -> str:
    """Return a bounded non-empty job id or raise a validation error."""
    if not isinstance(job_id, str) or not job_id or "\x00" in job_id or len(job_id) > _MAX_JOB_ID:
        invalid("job_id must be a non-empty bounded string", check="job_id")
    return job_id


def validated_body(body: object) -> str:
    """Return the exact non-empty body while enforcing the byte budget."""
    if not isinstance(body, str) or not body.strip():
        invalid("research body must be non-empty text", check="body")
    if "\x00" in body:
        invalid("research body must not contain NUL", check="body")
    if len(body.encode("utf-8")) > _MAX_BODY_BYTES:
        invalid("research body exceeds the import budget", check="body")
    return body


def validated_sources(sources: object) -> tuple[SourceRef, ...]:
    """Return the validated sources without resolving any link."""
    if not _is_tuple(sources):
        invalid("sources must be a tuple of SourceRef", check="sources")
    if len(sources) > _MAX_SOURCES:
        invalid("too many research sources", check="sources")
    return tuple(_source(item, index) for index, item in enumerate(sources))


def validated_result_slug(slug: object) -> str | None:
    """Return ``None`` for a derived slug, or one safe K01 component."""
    if slug is None:
        return None
    if not isinstance(slug, str):
        invalid("slug must be a string", check="slug")
    return validated_slug(slug)


def validated_expected_revision(expected_revision: object) -> int | None:
    """``None`` appends at the current head; otherwise ``0`` creates."""
    if expected_revision is None:
        return None
    if (
        not isinstance(expected_revision, int)
        or isinstance(expected_revision, bool)
        or expected_revision < 0
    ):
        invalid("expected_revision must be zero or a positive integer", check="expected_revision")
    return expected_revision


def unauthorized(project_id: str, job_id: str) -> NoReturn:
    """Refuse a job that the confirmed project does not own."""
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message="research job does not belong to the confirmed project",
        details={"check": "job_scope", "project_id": project_id, "job_id": job_id},
    )


def invalid(message: str, *, check: str) -> NoReturn:
    """Raise the stable validation error used by K05 inputs."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


def _is_tuple(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _source(value: object, index: int) -> SourceRef:
    if not isinstance(value, SourceRef):
        invalid("sources must contain SourceRef values", check="sources")
    return SourceRef(
        url=_url(value.url, index),
        title=_title(value.title, index),
    )


def _url(value: object, index: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > _MAX_URL
        or "\x00" in value
        or any(ord(char) < 0x20 or ord(char) == 0x7F or char.isspace() for char in value)
    ):
        invalid(f"source {index} must have a bounded URL", check="sources")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError:
        invalid(f"source {index} URL is malformed", check="sources")
    if (
        parts.scheme.lower() not in ("http", "https")
        or not parts.netloc
        or not host
        or parts.username is not None
        or parts.password is not None
        or port is not None
        and not 0 < port < 65536
    ):
        invalid(f"source {index} URL must be an absolute HTTP(S) address", check="sources")
    return value


def _title(value: object, index: int) -> str:
    if (
        not isinstance(value, str)
        or len(value) > _MAX_TITLE
        or "\x00" in value
        or any(ord(char) < 0x20 and char not in "\t" for char in value)
    ):
        invalid(f"source {index} title is not bounded text", check="sources")
    return value


__all__ = [
    "invalid",
    "unauthorized",
    "validated_body",
    "validated_expected_revision",
    "validated_job_id",
    "validated_result_slug",
    "validated_sources",
]
