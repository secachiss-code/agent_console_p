"""Server-side terminal lifecycle and scope lookup for the PTY RPC bindings.

The bindings own request validation and authorization. A service implementing
this port maps a session or PTY UUID to its project and current writer tab,
then performs the actual process operation. Keeping the port in presentation
avoids importing the infrastructure PTY manager across the layer boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TerminalOwner:
    """The session, project, and current writer of one live terminal."""

    session_id: str
    project_id: str
    writer_tab_id: str | None = None


class TerminalService(Protocol):
    """The terminal directory and lifecycle used by the PTY bindings."""

    def owner_of_session(self, session_id: str) -> TerminalOwner | None:
        """Return the owner of ``session_id``, or ``None`` when it is unknown."""
        ...

    def owner_of(self, pty_id: UUID) -> TerminalOwner | None:
        """Return the owner of ``pty_id``, or ``None`` when it is unknown."""
        ...

    async def create(self, session_id: str, cols: int, rows: int) -> object:
        """Start the session's PTY with the requested geometry."""
        ...

    async def resize(self, session_id: str, pty_id: UUID, cols: int, rows: int) -> object:
        """Resize one live PTY owned by ``session_id``."""
        ...

    def subscribe(self, session_id: str, pty_id: UUID) -> object:
        """Attach read-only output and return its subscription handle."""
        ...

    async def stop(self, session_id: str, pty_id: UUID) -> object:
        """Stop one live PTY; a repeated stop is a no-op."""
        ...


__all__ = ["TerminalOwner", "TerminalService"]
