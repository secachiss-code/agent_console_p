"""Capture the exact OIDs and diff of a two-phase worker integration.

S08 is the read-only first phase of ``session.integratePreview``. It loads the
confirmed session in the principal project, lets the trusted Git runner resolve
the worktree ``HEAD`` and the expected target ref to commit OIDs, and stores the
unified diff between those exact snapshots. The returned preview keeps the
project/session scope and an expiry so S07 can re-read the refs and refuse a
stale preview without moving any ref, index entry, or worktree file.

A session from another project is never accepted: the lookup is scoped by
``(project_id, session_id)`` and the loaded session is checked again before Git
runs. Preview creation is read-only for Git; only the injected preview store may
persist the metadata and diff bytes.
"""

from __future__ import annotations

import time
import uuid
from typing import final

from application.use_cases.preview_integration_dto import (
    IntegrationPreview,
    IntegrationSnapshot,
)
from application.use_cases.preview_integration_protocol import (
    ClockSource,
    IntegrationGit,
    IntegrationPreviewStore,
    PreviewIdFactory,
    PreviewSessionSource,
    Principal,
)
from application.use_cases.preview_integration_validation import (
    authorize_store,
    expiry,
    invalid,
    load_session,
    project,
    require_oid,
    required_diff,
    required_id,
    required_ref,
    save,
    session_text,
    worktree,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_DEFAULT_TTL_MS = 120_000
_DIFF_ROOT = ".aconsole/previews"
_PREVIEW_ID = "prv_"


class _SystemClock:
    def epoch_ms(self) -> int:
        return time.time_ns() // 1_000_000


@final
class PreviewIntegration:
    """Capture both OIDs and store the diff linked to a confirmed session."""

    def __init__(
        self,
        sessions: PreviewSessionSource,
        previews: IntegrationPreviewStore,
        git: IntegrationGit,
        *,
        clock: ClockSource | None = None,
        ttl_ms: int = _DEFAULT_TTL_MS,
        id_factory: PreviewIdFactory | None = None,
    ) -> None:
        if ttl_ms < 1:
            raise ValueError("ttl_ms must be a positive integer")
        self._sessions: PreviewSessionSource = sessions
        self._previews: IntegrationPreviewStore = previews
        self._git: IntegrationGit = git
        self._clock: ClockSource = _SystemClock() if clock is None else clock
        self._ttl_ms: int = ttl_ms
        self._id_factory: PreviewIdFactory = _new_preview_id if id_factory is None else id_factory

    async def preview(
        self,
        principal: Principal,
        session_id: str,
        expected_target_ref: str,
    ) -> IntegrationPreview:
        """Return a read-only preview for this exact session and target ref."""
        project_id = project(principal)
        safe_session_id = required_id(session_id, "session_id")
        target_ref = required_ref(expected_target_ref)
        authorize_store(self._previews, project_id)
        session = await load_session(self._sessions, project_id, safe_session_id)
        if session is None:
            raise invalid(
                f"session '{safe_session_id}' was not found in project {project_id}",
                check="session",
                session_id=safe_session_id,
                project_id=project_id,
            )
        stored_project = session_text(session, "project_id")
        stored_session = session_text(session, "session_id")
        if stored_project != project_id:
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message=(
                    f"session '{safe_session_id}' belongs to project "
                    f"{stored_project}, not {project_id}"
                ),
                details={
                    "check": "session_project",
                    "session_id": safe_session_id,
                    "project_id": project_id,
                },
            )
        if stored_session != safe_session_id:
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message="session lookup returned a different session",
                details={
                    "check": "session_identity",
                    "session_id": safe_session_id,
                },
            )
        root = worktree(session_text(session, "worktree_path"))
        snapshot: IntegrationSnapshot = await self._git.capture(root, target_ref)
        source_oid = require_oid(snapshot.source_oid, "source_oid")
        target_oid = require_oid(snapshot.target_oid, "target_oid")
        diff = required_diff(snapshot.diff)
        preview_id = required_id(self._id_factory(), "preview_id")
        expires_at_ms = expiry(self._clock, self._ttl_ms)
        preview = IntegrationPreview(
            source_oid,
            target_oid,
            f"{_DIFF_ROOT}/{preview_id}.diff",
            preview_id,
            project_id,
            safe_session_id,
            target_ref,
            expires_at_ms,
        )
        await save(self._previews, preview, diff)
        return preview

    async def execute(
        self,
        principal: Principal,
        session_id: str,
        expected_target_ref: str,
    ) -> IntegrationPreview:
        """Alias used by command routers that expose one ``execute`` method."""
        return await self.preview(principal, session_id, expected_target_ref)


async def preview(
    principal: Principal,
    session_id: str,
    expected_target_ref: str,
    *,
    sessions: PreviewSessionSource,
    previews: IntegrationPreviewStore,
    git: IntegrationGit,
    clock: ClockSource | None = None,
    ttl_ms: int = _DEFAULT_TTL_MS,
    id_factory: PreviewIdFactory | None = None,
) -> IntegrationPreview:
    """Module-level form of :meth:`PreviewIntegration.preview`."""
    use_case = PreviewIntegration(
        sessions,
        previews,
        git,
        clock=clock,
        ttl_ms=ttl_ms,
        id_factory=id_factory,
    )
    return await use_case.preview(principal, session_id, expected_target_ref)


def _new_preview_id() -> str:
    return f"{_PREVIEW_ID}{uuid.uuid7().hex}"


__all__ = [
    "ClockSource",
    "IntegrationGit",
    "IntegrationPreview",
    "IntegrationPreviewStore",
    "IntegrationSnapshot",
    "PreviewIdFactory",
    "PreviewIntegration",
    "PreviewSessionSource",
    "Principal",
    "preview",
]
