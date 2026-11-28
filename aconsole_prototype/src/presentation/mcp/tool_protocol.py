"""Session and call views for the MCP tools/call guard.

The mode, project, and allowed scope are taken from the confirmed session.
The handler receives the confirmed call. ``path`` is the normalized resource
path when the tool accepts one.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol


class ConfirmedSession(Protocol):
    """Session whose mode and project were confirmed before tools/call."""

    @property
    def mode(self) -> str: ...

    @property
    def project_id(self) -> str: ...

    @property
    def root(self) -> str: ...

    @property
    def scope(self) -> tuple[str, ...]: ...


class ConfirmedCall(Protocol):
    """Project context passed to a handler after the guard succeeds."""

    @property
    def project_id(self) -> str: ...

    @property
    def mode(self) -> str: ...

    @property
    def root(self) -> str: ...

    @property
    def scope(self) -> tuple[str, ...]: ...

    @property
    def name(self) -> str: ...

    @property
    def arguments(self) -> Mapping[str, str]: ...

    @property
    def path(self) -> str | None: ...
