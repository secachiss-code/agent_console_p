"""Parameters of the RPC commands that only the browser shell sends."""

from __future__ import annotations

import msgspec


class OpenWorkspaceParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    root: str


class SessionRefParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str


class RenameSessionParams(msgspec.Struct, frozen=True, kw_only=True):
    session_id: str
    title: str


class ForgetProjectParams(msgspec.Struct, frozen=True, kw_only=True):
    root: str


class ProjectRefParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """One generation of an open project, as ``project.list`` names it."""

    project_id: str
    epoch: str


class RegisterProfileParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    name: str
    executable: str


class WorkspacePanelParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str
    panel: str
    selection: str | None = None
    scope: str = "project"
    """Index search: ``project`` or ``all`` visible projects."""
    reindex: bool = False
    view: str = ""
    """Index screens: ``map``, ``file``, ``changes``, ``patch``, ``git`` or ``role``."""
    path: str | None = None
    role: str | None = None
    """``map``: the role filter; ``role``: the role to set for ``path`` (``""`` clears)."""
    mode: str | None = None
    """``changes``/``patch``: ``worktree``, ``staged``, ``head``, ``commit``, ``between``
    or ``local`` (a project without Git)."""
    target: str | None = None
    base: str | None = None
    parent: int = 1
