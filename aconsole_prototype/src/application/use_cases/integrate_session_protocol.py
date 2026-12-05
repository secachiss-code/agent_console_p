"""Ports used by the S07 integration apply."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Protocol

from application.use_cases.integrate_session_dto import IntegrationOids
from application.use_cases.preview_integration_dto import IntegrationPreview


class Principal(Protocol):
    """The authenticated caller for one confirmed session."""

    @property
    def project_id(self) -> str:
        """The project that owns the previewed session."""
        ...

    @property
    def session_id(self) -> str:
        """The session whose worktree and target ref are integrated."""
        ...


class SessionLocks(Protocol):
    """The writer lock of the integration session."""

    def lock_writer(
        self,
        principal: Principal,
    ) -> AbstractAsyncContextManager[None]:
        """Hold the single-writer lock while OIDs are checked and swapped."""
        ...


class IntegrationGit(Protocol):
    """A trusted Git boundary that reads both OIDs and applies one CAS."""

    async def read_oids(
        self,
        worktree: Path,
        target_ref: str,
    ) -> IntegrationOids:
        """Resolve the current session ``HEAD`` and target ref commits."""
        ...

    async def compare_and_swap(
        self,
        worktree: Path,
        target_ref: str,
        source_oid: str,
        expected_target_oid: str,
    ) -> bool:
        """Move ``target_ref`` only if it still names ``expected_target_oid``."""
        ...


class IntegrationAudit(Protocol):
    """Durable success journal for the confirmed integration versions."""

    async def record_success(
        self,
        preview: IntegrationPreview,
        *,
        confirmed_source_oid: str,
        confirmed_target_oid: str,
        at_ms: int,
    ) -> str:
        """Store one success row and return its audit id."""
        ...


__all__ = [
    "IntegrationAudit",
    "IntegrationGit",
    "Principal",
    "SessionLocks",
]
