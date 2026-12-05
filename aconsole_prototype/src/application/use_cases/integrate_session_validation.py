"""Scope, expiry, OID, and digest checks for the S07 integration apply."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from application.use_cases.preview_integration_dto import IntegrationPreview
from application.use_cases.preview_integration_protocol import (
    ClockSource,
    IntegrationPreviewStore,
    PreviewSessionSource,
)
from application.use_cases.preview_integration_validation import (
    invalid,
    load_session,
    require_oid,
    required_ref,
    session_text,
    worktree,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_DIGEST_PREFIX = "session.integrate.v1"
STALE_HINT = "Re-run session.integratePreview to inspect the updated diff"


async def load_preview(
    previews: IntegrationPreviewStore,
    project_id: str,
    session_id: str,
    preview_id: str,
) -> IntegrationPreview:
    """Load one preview and reject a row from another project or session."""
    preview = await previews.load(project_id, session_id, preview_id)
    if preview is None:
        raise invalid(
            f"integration preview '{preview_id}' was not found in the session scope",
            check="preview",
            preview_id=preview_id,
        )
    if (preview.project_id, preview.session_id) != (project_id, session_id):
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message="Integration preview is outside the session scope",
            details={
                "check": "scope",
                "preview_id": preview_id,
                "preview_project_id": preview.project_id,
                "preview_session_id": preview.session_id,
                "project_id": project_id,
                "session_id": session_id,
            },
        )
    return preview


async def session_root(
    sessions: PreviewSessionSource,
    project_id: str,
    session_id: str,
) -> Path:
    """Load the session and return its absolute worktree path."""
    session = await load_session(sessions, project_id, session_id)
    if session is None:
        raise invalid(
            f"session '{session_id}' was not found in project {project_id}",
            check="session",
            session_id=session_id,
            project_id=project_id,
        )
    stored_project = session_text(session, "project_id")
    stored_session = session_text(session, "session_id")
    if (stored_project, stored_session) != (project_id, session_id):
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message="session lookup returned a different session or project",
            details={
                "check": "session_identity",
                "session_id": session_id,
                "project_id": project_id,
            },
        )
    return worktree(session_text(session, "worktree_path"))


def validate_preview(preview: IntegrationPreview, preview_id: str) -> None:
    """Reject a stored preview whose identity or Git fields are unusable."""
    if preview.preview_id != preview_id:
        raise invalid(
            "stored preview does not match the requested preview id",
            check="preview_id",
            preview_id=preview_id,
        )
    _ = require_oid(preview.source_oid, "preview_source_oid")
    _ = require_oid(preview.target_oid, "preview_target_oid")
    _ = required_ref(preview.expected_target_ref)
    if preview.expires_at_ms < 1:
        raise invalid(
            "stored preview.expires_at_ms is not usable",
            check="expires_at_ms",
            preview_id=preview_id,
        )


def expired_error(preview_id: str) -> AconsoleError:
    """Return the canonical stale error for an expired preview."""
    return AconsoleError(
        code=ErrorCode.MERGE_PREVIEW_STALE,
        category=ErrorCategory.VALIDATION,
        message="Integration preview has expired",
        hint=STALE_HINT,
        details={"check": "expiry", "preview_id": preview_id},
    )


def cas_lost_error(preview: IntegrationPreview) -> AconsoleError:
    """Return the canonical stale error for a lost target-ref CAS."""
    return AconsoleError(
        code=ErrorCode.MERGE_PREVIEW_STALE,
        category=ErrorCategory.DOMAIN,
        message="Target ref changed between preview and integration",
        hint=STALE_HINT,
        details={
            "check": "target_cas",
            "preview_id": preview.preview_id,
            "target_ref": preview.expected_target_ref,
        },
    )


def action_digest(preview: IntegrationPreview) -> str:
    """Bind one confirm token to the exact preview, OIDs, ref, scope, and TTL."""
    payload = (
        _DIGEST_PREFIX,
        preview.preview_id,
        preview.project_id,
        preview.session_id,
        preview.expected_target_ref,
        preview.source_oid,
        preview.target_oid,
        preview.expires_at_ms,
    )
    canonical = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def now_ms(clock: ClockSource) -> int:
    """Read the shared wall clock in epoch milliseconds."""
    epoch_ms: object = getattr(clock, "epoch_ms", None)
    if callable(epoch_ms):
        raw: object = epoch_ms()
    elif callable(clock):
        raw = clock()
    else:
        raise TypeError("clock must expose epoch_ms() or be callable")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise invalid("clock returned an unusable epoch time", check="clock")
    return raw


__all__ = [
    "STALE_HINT",
    "action_digest",
    "cas_lost_error",
    "expired_error",
    "load_preview",
    "now_ms",
    "session_root",
    "validate_preview",
]
