"""Apply one locked integration and store its confirmed versions."""

from __future__ import annotations

import asyncio
from pathlib import Path

from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from application.use_cases.integrate_session_dto import (
    IntegrationResult,
    integration_result,
)
from application.use_cases.integrate_session_protocol import (
    IntegrationAudit,
    IntegrationGit,
    Principal,
)
from application.use_cases.integrate_session_validation import cas_lost_error
from application.use_cases.preview_integration_dto import IntegrationPreview
from application.use_cases.preview_integration_validation import require_oid
from domain.entities.work_session import WorkSession


async def integrate_locked(
    git: IntegrationGit,
    confirm: ConsumeConfirmToken,
    audit: IntegrationAudit,
    principal: Principal,
    preview: IntegrationPreview,
    root: Path,
    token: str,
    digest: str,
    now_ms: int,
) -> IntegrationResult:
    """Re-read both OIDs, consume the token, CAS the target, then audit."""
    actual = await git.read_oids(root, preview.expected_target_ref)
    WorkSession.assert_integration_fresh(
        preview.source_oid,
        preview.target_oid,
        require_oid(actual.source_oid, "source_oid"),
        require_oid(actual.target_oid, "target_oid"),
    )
    _ = await asyncio.to_thread(
        confirm.execute,
        principal,
        token,
        digest,
    )
    applied = await git.compare_and_swap(
        root,
        preview.expected_target_ref,
        preview.source_oid,
        preview.target_oid,
    )
    if not applied:
        raise cas_lost_error(preview)
    return await record_success(audit, preview, now_ms)


async def record_success(
    audit: IntegrationAudit,
    preview: IntegrationPreview,
    now_ms: int,
) -> IntegrationResult:
    """Store the confirmed source/target versions after the Git effect."""
    confirmed = preview.source_oid
    try:
        audit_id = await audit.record_success(
            preview,
            confirmed_source_oid=confirmed,
            confirmed_target_oid=confirmed,
            at_ms=now_ms,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        return integration_result(
            preview,
            audit_id="",
            status="outcome_unknown",
            reason="audit_failed",
        )
    return integration_result(preview, audit_id=audit_id)


__all__ = ["integrate_locked", "record_success"]
