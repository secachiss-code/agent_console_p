"""The etag of a project answer: what lets an agent ask again with ``if_none_match``."""

from __future__ import annotations

import hashlib

import msgspec

from bootstrap.context_economy import ContextEconomy
from contracts.project_state_dto import (
    FileContext,
    FindingsPage,
    ProjectStatus,
    RunsPage,
)
from contracts.project_tools import ProjectQuery
from contracts.project_unchanged_dto import Unchanged

type Answer = ProjectStatus | FindingsPage | RunsPage | FileContext


def answer_etag(found: Answer) -> str:
    """A digest of what the answer says; the time of the last file comparison is left out."""
    plain = msgspec.structs.replace(
        found, etag="", freshness=msgspec.structs.replace(found.freshness, observed_at_ms=None))
    return hashlib.sha256(msgspec.json.encode(plain)).hexdigest()[:24]


def conditional(
    session: str, method: str, query: ProjectQuery, found: Answer,
    economy: ContextEconomy | None,
) -> Answer | Unchanged:
    """The answer with its ``etag``, or ``unchanged`` when the agent already holds it.

    The etag of the last answer to the same question is kept in the project's
    temporary cache; its hits show how often agents ask again for the same state.
    """
    etag = answer_etag(found)
    found = msgspec.structs.replace(found, etag=etag)
    if economy is None:
        return found
    if economy.cache is not None:
        question = msgspec.json.encode(msgspec.structs.replace(query, if_none_match=""))
        key = f"{session}|{method}|{hashlib.sha256(question).hexdigest()[:32]}"
        _ = economy.cache.fetch("answer", key)
        _ = economy.cache.store("answer", key, etag.encode())
    asked = getattr(query, "if_none_match", "")
    if asked and asked == etag and economy.conditional():
        return Unchanged(etag=etag, freshness=found.freshness,
                         detail=getattr(found, "detail", "full"))
    return found
