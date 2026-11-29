"""Input checks and canonical refusals for the K01 concept save.

Every check runs before the scoped unit of work is called. The slug is one
safe path component, so ``../outside`` is a scope violation and never reaches
persistence. ``expected_revision`` is ``0`` for creation or a positive head
value. The body must match the ``concept_revisions`` check constraints.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import NoReturn

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_source import ConceptSource
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_RESEARCH_MODES: tuple[str, ...] = ("perplexity_concept", "perplexity_deep", "manual")
_AUTHOR_ROLES: tuple[str, ...] = ("human", "agent", "system")
_CONCEPT_STATUSES: tuple[str, ...] = ("draft", "verified", "deprecated", "superseded")


def validated_project_id(project_id: str) -> str:
    """Reject an empty or malformed project id before any writer call."""
    raw = _as_object(project_id)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        invalid("project_id must be a non-empty string", field="project_id")
    return raw


def validated_slug(slug: str) -> str:
    """Reject path-like slugs before the unit of work is reached.

    A concept slug is one safe component, not a file path. Parent components,
    separators, NUL bytes, control characters, and surrounding whitespace are
    refused. ``../outside`` is therefore a ``SCOPE_VIOLATION`` and never
    reaches persistence.
    """
    raw = _as_object(slug)
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        invalid("slug must be a non-empty string without surrounding whitespace", field="slug")
    if "\x00" in raw:
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message="Concept slug contains a NUL byte",
            details={"slug": raw},
        )
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw):
        invalid("slug must not contain control characters", field="slug")
    component = PurePosixPath(raw)
    if (
        "/" in raw
        or "\\" in raw
        or component.is_absolute()
        or component.name != raw
        or raw in (".", "..")
    ):
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message=f"Concept slug '{raw}' is not a single safe path component",
            details={"slug": raw},
        )
    return raw


def validated_expected_revision(expected_revision: int) -> int:
    """``0`` creates; a positive value updates that exact head."""
    raw = _as_object(expected_revision)
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
        invalid(
            "expected_revision must be zero or a positive integer",
            field="expected_revision",
        )
    return raw


def validated_body(body: ConceptBody) -> ConceptBody:
    """Check body fields against the state schema before the writer."""
    raw = _as_object(body)
    if not isinstance(raw, ConceptBody):
        invalid("body must be a ConceptBody", field="body")
    if not isinstance(_as_object(raw.title), str):
        invalid("body.title must be a string", field="title")
    if not isinstance(_as_object(raw.summary), str):
        invalid("body.summary must be a string", field="summary")
    if not isinstance(_as_object(raw.markdown_content), str):
        invalid("body.markdown_content must be a string", field="markdown_content")
    if raw.research_mode not in _RESEARCH_MODES:
        invalid(
            f"research_mode must be one of {_RESEARCH_MODES}",
            field="research_mode",
        )
    if raw.author_role not in _AUTHOR_ROLES:
        invalid(
            f"author_role must be one of {_AUTHOR_ROLES}",
            field="author_role",
        )
    if raw.status not in _CONCEPT_STATUSES:
        invalid(
            f"status must be one of {_CONCEPT_STATUSES}",
            field="status",
        )
    prompt_used = _as_object(raw.prompt_used)
    if raw.prompt_used is not None and not isinstance(prompt_used, str):
        invalid("prompt_used must be a string or None", field="prompt_used")
    commit_oid = _as_object(raw.verified_commit_oid)
    if raw.verified_commit_oid is not None and not isinstance(commit_oid, str):
        invalid(
            "verified_commit_oid must be a string or None",
            field="verified_commit_oid",
        )
    for source in raw.sources:
        _validated_source(source)
    return raw


def revision_conflict(slug: str, expected: int, current: int) -> NoReturn:
    """Raise the canonical optimistic-lock conflict for one slug."""
    raise AconsoleError(
        code=ErrorCode.CONCEPT_REVISION_CONFLICT,
        category=ErrorCategory.DOMAIN,
        message=(f"Concept '{slug}' revision mismatch: expected {expected}, actual {current}"),
        hint="Read the latest revision with concept_get before saving an update",
        details={
            "slug": slug,
            "expected_revision": expected,
            "current_revision": current,
        },
    )


def project_scope_violation(project_id: str, stored_project_id: object) -> AconsoleError:
    """Build the refusal for a slug owned by another project."""
    return AconsoleError(
        code=ErrorCode.SCOPE_VIOLATION,
        category=ErrorCategory.SECURITY,
        message="Concept slug belongs to another project",
        details={
            "project_id": project_id,
            "stored_project_id": stored_project_id,
        },
    )


def invalid(message: str, *, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"field": field},
    )


def _validated_source(source: object) -> None:
    if isinstance(source, (str, ConceptSource, Mapping)):
        return
    invalid("sources must contain strings, ConceptSource, or string mappings", field="sources")


def _as_object(value: object) -> object:
    """Keep runtime checks useful without a typing-only cast."""
    return value


__all__ = [
    "invalid",
    "project_scope_violation",
    "revision_conflict",
    "validated_body",
    "validated_expected_revision",
    "validated_project_id",
    "validated_slug",
]
