"""Apply one previewed integration only while both OIDs are still current.

S07 is the write phase of ``session.integrate``. It loads the S08 preview in
the principal project/session scope, rejects an expired preview, and then
holds the session writer lock while the trusted Git boundary re-reads the
source ``HEAD`` and the expected target ref. Both values are compared with
:meth:`WorkSession.assert_integration_fresh` before the one-shot confirmation
is consumed.

The target ref is moved with a Git compare-and-swap keyed by the previewed
target OID. A target that changed after the re-read makes the CAS lose without
touching either ref. Only after that confirmed update does the audit port store
the confirmed source/target versions and return :class:`IntegrationResult`.
"""

from __future__ import annotations

import time

from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from application.use_cases.integrate_session_dto import (
    Failure,
    IntegrationOids,
    IntegrationResult,
    Status,
)
from application.use_cases.integrate_session_protocol import (
    IntegrationAudit,
    IntegrationGit,
    Principal,
    SessionLocks,
)
from application.use_cases.integrate_session_steps import integrate_locked
from application.use_cases.integrate_session_validation import (
    action_digest,
    expired_error,
    load_preview,
    now_ms,
    session_root,
    validate_preview,
)
from application.use_cases.preview_integration_dto import IntegrationPreview
from application.use_cases.preview_integration_protocol import (
    ClockSource,
    IntegrationPreviewStore,
    PreviewSessionSource,
)
from application.use_cases.preview_integration_validation import (
    authorize_store,
    project,
    required_id,
)
from core.errors.aconsole_error import AconsoleError


class _SystemClock:
    def epoch_ms(self) -> int:
        return time.time_ns() // 1_000_000


class IntegrateSession:
    """Revalidate one S08 preview, apply its Git CAS, then audit success."""

    def __init__(
        self,
        sessions: PreviewSessionSource,
        previews: IntegrationPreviewStore,
        git: IntegrationGit,
        locks: SessionLocks,
        audit: IntegrationAudit,
        confirm: ConsumeConfirmToken,
        clock: ClockSource | None = None,
    ) -> None:
        self._sessions: PreviewSessionSource = sessions
        self._previews: IntegrationPreviewStore = previews
        self._git: IntegrationGit = git
        self._locks: SessionLocks = locks
        self._audit: IntegrationAudit = audit
        self._confirm: ConsumeConfirmToken = confirm
        self._clock: ClockSource = _SystemClock() if clock is None else clock

    async def integrate(
        self,
        principal: Principal,
        preview_id: str,
        confirm_token: str,
    ) -> IntegrationResult:
        """Apply ``preview_id`` when both previewed OIDs are still current."""
        project_id = project(principal)
        session_id = required_id(
            getattr(principal, "session_id", None),
            "session_id",
        )
        safe_preview_id = required_id(preview_id, "preview_id")
        token = required_id(confirm_token, "confirm_token")
        authorize_store(self._previews, project_id)
        preview = await load_preview(
            self._previews,
            project_id,
            session_id,
            safe_preview_id,
        )
        validate_preview(preview, safe_preview_id)
        confirmed_at_ms = now_ms(self._clock)
        if preview.is_expired(confirmed_at_ms):
            raise expired_error(safe_preview_id)
        root = await session_root(self._sessions, project_id, session_id)
        digest = action_digest(preview)

        refusal: AconsoleError | None = None
        async with self._locks.lock_writer(principal):
            try:
                return await integrate_locked(
                    self._git,
                    self._confirm,
                    self._audit,
                    principal,
                    preview,
                    root,
                    token,
                    digest,
                    confirmed_at_ms,
                )
            except AconsoleError as error:
                refusal = error
        assert refusal is not None
        raise refusal

    async def execute(
        self,
        principal: Principal,
        preview_id: str,
        confirm_token: str,
    ) -> IntegrationResult:
        """Alias used by command routers that expose one ``execute`` method."""
        return await self.integrate(principal, preview_id, confirm_token)


async def integrate(
    principal: Principal,
    preview_id: str,
    confirm_token: str,
    *,
    sessions: PreviewSessionSource,
    previews: IntegrationPreviewStore,
    git: IntegrationGit,
    locks: SessionLocks,
    audit: IntegrationAudit,
    confirm: ConsumeConfirmToken,
    clock: ClockSource | None = None,
) -> IntegrationResult:
    """Module-level form of :meth:`IntegrateSession.integrate`."""
    use_case = IntegrateSession(
        sessions,
        previews,
        git,
        locks,
        audit,
        confirm,
        clock,
    )
    return await use_case.integrate(principal, preview_id, confirm_token)


__all__ = [
    "ClockSource",
    "ConsumeConfirmToken",
    "Failure",
    "IntegrateSession",
    "IntegrationAudit",
    "IntegrationGit",
    "IntegrationOids",
    "IntegrationPreview",
    "IntegrationPreviewStore",
    "IntegrationResult",
    "Principal",
    "PreviewSessionSource",
    "SessionLocks",
    "Status",
    "action_digest",
    "integrate",
]
