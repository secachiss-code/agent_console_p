"""The answer to a project question the agent already holds (``if_none_match``, 0.2.27)."""

from __future__ import annotations

import msgspec

from contracts.project_state_dto import Freshness


class Unchanged(msgspec.Struct, frozen=True, kw_only=True):
    """The agent already holds this answer: it named its ``etag`` in ``if_none_match``."""

    unchanged: bool = True
    etag: str
    freshness: Freshness
    detail: str = "full"
