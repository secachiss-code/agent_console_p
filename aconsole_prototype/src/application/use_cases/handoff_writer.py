"""Transfer the single writer of a work session to another tab.

``HandoffWriter`` is the application boundary for H09. It validates the
authenticated project, the session id, and the target tab before any writer
call. When a process gate is supplied, the gate must confirm that the previous
owner's process has stopped; an unconfirmed stop is refused without touching
the stored writer.

The scoped unit of work loads the session in the published writer, verifies
that the authenticated tab is still the stored owner, calls
:meth:`WorkSession.handoff_writer`, persists the new owner with a guarded
update, and inserts exactly one handover row in the same transaction. A failed
insert rolls the owner update back, so a session never changes owner without
its handover record. After the commit the previous caller is no longer the
writer and its next mutation is refused by the normal owner check.
"""

from __future__ import annotations

from typing import final

from application.use_cases.handoff_writer_protocol import (
    HandoffProcessGate,
    HandoffWriterUnitOfWork,
    Principal,
    WriterState,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@final
class HandoffWriter:
    """Validate one handoff request, then let the scoped writer commit it."""

    def __init__(
        self,
        uow: HandoffWriterUnitOfWork,
        processes: HandoffProcessGate | None = None,
    ) -> None:
        self._uow: HandoffWriterUnitOfWork = uow
        self._processes: HandoffProcessGate | None = processes

    async def handoff(
        self,
        principal: Principal,
        session_id: str,
        new_tab_id: str,
    ) -> WriterState:
        """Transfer ``session_id`` from the principal tab to ``new_tab_id``."""
        safe_session_id = _required_id(session_id, "session_id")
        safe_new_tab_id = _required_id(new_tab_id, "new_tab_id")
        _authorize_project(principal, self._uow.project_id)
        tab_id = _required_tab(principal)
        await self._confirm_stopped(safe_session_id)
        return await self._uow.handoff(safe_session_id, tab_id, safe_new_tab_id)

    async def execute(
        self,
        principal: Principal,
        session_id: str,
        new_tab_id: str,
    ) -> WriterState:
        """Alias used by command routers that expose one ``execute`` method."""
        return await self.handoff(principal, session_id, new_tab_id)

    async def _confirm_stopped(self, session_id: str) -> None:
        gate = self._processes
        if gate is None:
            return
        if not await gate.confirm_stopped(session_id):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"cannot handoff session '{session_id}': its process is still running",
                hint="Stop the previous writer process, then retry session.handoff",
                details={"check": "process_stopped", "session_id": session_id},
            )


def _required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _required_tab(principal: Principal) -> str:
    raw: object = getattr(principal, "tab_id", None)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise _invalid("principal.tab_id must be a non-empty string", check="tab")
    return raw


def _authorize_project(principal: Principal, project_id: str) -> None:
    if getattr(principal, "project_id", None) != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot handoff a writer in project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "HandoffProcessGate",
    "HandoffWriter",
    "HandoffWriterUnitOfWork",
    "Principal",
    "WriterState",
]
