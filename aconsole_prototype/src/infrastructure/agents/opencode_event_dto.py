"""One OpenCode SSE event and the state shared between consecutive events.

The event carries one complete ``data:`` line, a JSON text, or an already
decoded object. ``state`` is shared by the stream adapter so a child session
link and the queue of pending permission IDs survive between lines. A one-off
call to ``normalize_opencode`` gets a fresh state of its own.

``root_of`` walks a child-to-parent chain. The adapter stores the root session
once, so a successful child completion cannot mark the root turn finished.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.tools.json_text_parser import JsonValue


@dataclass(slots=True)
class OpenCodeState:
    """Mutable stream state for one OpenCode tab."""

    root_session_id: str | None = None
    status: str | None = None
    children: dict[str, str] = field(default_factory=dict)
    pending_permissions: dict[str, str] = field(default_factory=dict)

    def root_of(self, session_id: str) -> str:
        """Return the highest known ancestor of ``session_id``."""
        current = session_id
        seen: set[str] = set()
        while current in self.children and current not in seen:
            seen.add(current)
            current = self.children[current]
        return current

    def remember_child(self, session_id: str, parent_id: str) -> None:
        """Link a child session to its parent and learn the root once."""
        self.children[session_id] = parent_id
        if self.root_session_id is None or self.root_session_id == session_id:
            self.root_session_id = self.root_of(parent_id)

    def pending_ids(self) -> tuple[str, ...]:
        """Return pending permission IDs in arrival order."""
        return tuple(self.pending_permissions)


@dataclass(frozen=True, slots=True)
class OpenCodeEvent:
    """A finished OpenCode SSE update, already separated from the transport.

    ``line`` is normally the raw text after ``data:``. A decoded object is
    accepted for callers that already parsed the frame. ``state`` defaults to
    a fresh state for a single event; a stream adapter passes its own shared
    state explicitly.
    """

    line: bytes | str | dict[str, JsonValue]
    state: OpenCodeState = field(default_factory=OpenCodeState)

    @property
    def status(self) -> str | None:
        return self.state.status


__all__ = ["OpenCodeEvent", "OpenCodeState"]
