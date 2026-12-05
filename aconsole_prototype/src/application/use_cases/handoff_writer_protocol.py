"""Ports used by the H09 writer handoff.

The handoff boundary transfers the single worktree writer only after the
previous owner's process has stopped. ``HandoffProcessGate`` is that
confirmation port: an implementation may consult the live PTY registry, while
tests can supply a deterministic gate. The unit of work owns the database
transaction; it never commits.
"""

from __future__ import annotations

from typing import Protocol

from application.use_cases.acquire_writer_protocol import Principal, WriterState


class HandoffProcessGate(Protocol):
    """Confirmation that the previous writer no longer has a live process."""

    async def confirm_stopped(self, session_id: str) -> bool:
        """Return true only after a coordinated stop of the previous process."""
        ...


class HandoffWriterUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def handoff(
        self,
        session_id: str,
        tab_id: str,
        new_tab_id: str,
    ) -> WriterState:
        """Transfer the writer and store the handover in one transaction."""
        ...


__all__ = [
    "HandoffProcessGate",
    "HandoffWriterUnitOfWork",
    "Principal",
    "WriterState",
]
