"""Ports used by the H08 boot recovery."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.recover_attempts_dto import RecoverySummary


class RecoverAttemptsUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project whose stale attempts may be recovered."""
        ...

    async def recover_attempts(
        self,
        project_id: str,
        boot_id: str,
    ) -> RecoverySummary:
        """Abandon stale running attempts in one writer transaction."""
        ...


__all__ = ["RecoverAttemptsUnitOfWork"]
