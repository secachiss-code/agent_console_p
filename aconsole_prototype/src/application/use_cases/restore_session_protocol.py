"""Ports used by the H14 restore of an archived work session.

The restore boundary returns a session to the active state only while the
stored workspace is still present. ``RestoreSessionUnitOfWork`` owns the
database transaction; it never commits. The writer lease stays free: restore
changes the session state but does not take the worktree.
"""

from __future__ import annotations

from typing import Protocol

from contracts.snapshot_dto import SessionSnapshot


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...


class RestoreSessionUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def restore(self, session_id: str) -> SessionSnapshot:
        """Restore one archived session and return the committed snapshot."""
        ...


__all__ = [
    "Principal",
    "RestoreSessionUnitOfWork",
    "SessionSnapshot",
]
