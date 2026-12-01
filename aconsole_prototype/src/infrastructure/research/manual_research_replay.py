"""Read the committed revision pointer from a K05 import replay row.

The replay outcome is written by K05 in the same transaction as the revision.
A missing, malformed, or mismatched pointer is refused as an unreadable replay
rather than silently returning a different revision.
"""

from __future__ import annotations

import sqlite3
from typing import NoReturn

from application.use_cases.concept_revision import ConceptRevision
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser, JsonValue
from infrastructure.persistence import concept_revision_ops as revision_ops
from infrastructure.persistence.replay_store import ReplayRecord
from infrastructure.research.manual_research_validation import invalid


def replayed_revision(
    connection: sqlite3.Connection,
    project_id: str,
    replay: ReplayRecord,
) -> ConceptRevision:
    """Return the revision named by ``replay`` or refuse the stored pointer."""
    try:
        raw = JsonTextParser(replay.outcome_json).parse()
    except AconsoleError:
        _bad_outcome()
    if not isinstance(raw, dict):
        _bad_outcome()
    slug = _text(raw, "slug")
    revision_id = _text(raw, "revision_id")
    revision_num = _number(raw, "revision_num")
    revision = revision_ops.load_revision(connection, project_id, slug, revision_num)
    if revision is None or revision.revision_id != revision_id:
        _bad_outcome()
    return revision


def _text(raw: dict[str, JsonValue], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        _bad_outcome()
    return value


def _number(raw: dict[str, JsonValue], key: str) -> int:
    value = raw.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        _bad_outcome()
    return value


def _bad_outcome() -> NoReturn:
    invalid("manual research replay outcome is not readable", check="replay_outcome")


__all__ = ["replayed_revision"]
