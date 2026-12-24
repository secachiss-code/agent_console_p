"""Questions about the live project state; ``if_none_match`` names an answer already held."""

from __future__ import annotations

import msgspec


class StatusQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    if_none_match: str = ""


class FindingsQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    path: str = ""
    """A file, or a folder with everything below it."""
    rule: str = ""
    severity: str = ""
    extension: str = ""
    """Only findings of this extension, such as ``ruff``."""
    since_start: bool = False
    check_id: str = ""
    search: str = ""
    """A piece of the path, the rule or the message, in any case."""
    role: str = ""
    """Only files of this role: ``source``, ``test`` or ``ci``; empty for all."""
    limit: int = 20
    cursor: str = ""
    detail: str = ""
    """``compact`` or ``full``; empty takes the project's setting (full for the browser)."""
    if_none_match: str = ""


class RunsQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    run_id: str = ""
    failed: bool = False
    """Only the last failed runs of enabled checks."""
    limit: int = 20
    cursor: str = ""
    if_none_match: str = ""


class FileQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    path: str
    detail: str = ""
    """``compact`` or ``full``; empty takes the project's setting (full for the browser)."""
    if_none_match: str = ""


class GroupsQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Groups of the findings that the filters choose; the filters are those of findings."""

    group_by: str = "rule"
    """``rule``, ``file``, ``check`` or ``directory``."""
    parent: str = ""
    """For ``directory``: the folder whose direct children are the groups."""
    path: str = ""
    rule: str = ""
    severity: str = ""
    extension: str = ""
    check_id: str = ""
    search: str = ""
    since_start: bool = False
    role: str = ""
    limit: int = 50
    cursor: str = ""


class SnippetQuery(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    path: str
    line: int
    digest: str = ""
    """The bytes the finding was made from; another digest marks the snippet stale."""
    around: int = 8
