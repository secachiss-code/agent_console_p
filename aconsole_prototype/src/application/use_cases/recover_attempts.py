"""Reconcile unfinished L2 attempts when the daemon boots.

``RecoverAttempts`` is the application boundary for H08. The startup path
passes the authenticated project and the boot identity that now owns every
live lease. The scoped unit of work reloads the running attempts inside the
published writer, selects only rows whose node lease belongs to another boot
(or to a legacy row with a NULL boot id), marks each attempt ``ABANDONED``,
clears the stale lease, and returns the node through the domain transition.
An attempt from the current boot, every gate receipt, and every operation
replay stay unchanged. A second recovery finds no stale row and reports zero.
"""

from __future__ import annotations

from typing import final

from application.use_cases.recover_attempts_dto import RecoverySummary
from application.use_cases.recover_attempts_protocol import RecoverAttemptsUnitOfWork
from application.use_cases.recover_attempts_validation import (
    authorize_project,
    validated_boot_id,
    validated_project_id,
)


@final
class RecoverAttempts:
    """Validate one boot identity, then let the scoped writer recover rows."""

    def __init__(self, uow: RecoverAttemptsUnitOfWork) -> None:
        self._uow: RecoverAttemptsUnitOfWork = uow

    async def recover(
        self,
        project_id: str,
        boot_id: str,
    ) -> RecoverySummary:
        """Abandon every running attempt owned by a previous boot."""
        safe_project = validated_project_id(project_id)
        safe_boot = validated_boot_id(boot_id)
        authorize_project(safe_project, self._uow.project_id)
        return await self._uow.recover_attempts(safe_project, safe_boot)

    async def recover_attempts(
        self,
        project_id: str,
        boot_id: str,
    ) -> RecoverySummary:
        """Alias used by startup routers that name the command explicitly."""
        return await self.recover(project_id, boot_id)

    async def execute(
        self,
        project_id: str,
        boot_id: str,
    ) -> RecoverySummary:
        """Alias used by command bindings that expose one ``execute`` method."""
        return await self.recover(project_id, boot_id)


async def recover_attempts(
    project_id: str,
    boot_id: str,
    uow: RecoverAttemptsUnitOfWork,
) -> RecoverySummary:
    """Module-level form of :meth:`RecoverAttempts.recover`."""
    return await RecoverAttempts(uow).recover(project_id, boot_id)


__all__ = [
    "RecoverAttempts",
    "RecoverAttemptsUnitOfWork",
    "RecoverySummary",
    "recover_attempts",
]
