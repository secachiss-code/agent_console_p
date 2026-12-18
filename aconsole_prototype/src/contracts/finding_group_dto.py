"""Groups of findings for lists, charts and the map, and the code around one finding."""

from __future__ import annotations

import msgspec

from contracts.project_query_dto import GroupsQuery as GroupsQuery
from contracts.project_query_dto import SnippetQuery as SnippetQuery
from contracts.project_state_dto import Freshness, SeverityCounts


class FindingGroup(msgspec.Struct, frozen=True, kw_only=True):
    """``kind``: rule, check, file or directory; a rule is named by extension, check and rule."""

    kind: str
    key: str
    """Stable within its kind; the path of a file or folder."""
    extension_id: str = ""
    check_id: str = ""
    rule: str = ""
    path: str = ""
    leaf: bool = True
    """For ``directory``: a file, not a folder."""
    count: int
    errors: int
    warnings: int
    notes: int
    files: int
    sample: str = ""
    """One message of the group, for a rule without a title."""


class GroupsPage(msgspec.Struct, frozen=True, kw_only=True):
    """Exact sums of every finding the filters choose, and one page of their groups."""

    freshness: Freshness
    group_by: str
    parent: str = ""
    total: int
    files: int
    totals: SeverityCounts
    groups: int
    """How many groups there are in all pages."""
    items: tuple[FindingGroup, ...]
    next_cursor: str | None = None


class Snippet(msgspec.Struct, frozen=True, kw_only=True):
    """``state``: ok, changed (the file moved on since the report), missing, unread, range."""

    path: str
    state: str
    first_line: int = 0
    lines: tuple[str, ...] = ()
    target: int = 0
    """The line the finding names; zero when the bytes cannot be trusted to match it."""
    digest: str = ""
    truncated: bool = False
    reason: str = ""
