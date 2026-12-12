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
