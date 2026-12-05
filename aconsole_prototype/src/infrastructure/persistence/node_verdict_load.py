"""Scoped row loads for the H25 gate-verdict writer."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import AttemptStatus
from infrastructure.persistence.node_verdict_errors import missing
from infrastructure.persistence.node_verdict_sql import SELECT_ATTEMPT, SELECT_SCOPED_NODE
from infrastructure.persistence.plan_mappers import row_to_node
from infrastructure.persistence.plan_queries import one


@dataclass(frozen=True, slots=True)
class AttemptRow:
    """The attempt fields the verdict writer must inspect."""

    attempt_id: str
    node_id: str
    attempt_no: int
    status: AttemptStatus


def load_node(connection: sqlite3.Connection, project_id: str, node_id: str) -> PlanNode:
    """Load one node only from the writer's project."""
    row = one(connection, SELECT_SCOPED_NODE, (node_id, project_id))
    if row is None:
        missing("plan node", node_id, "node_scope")
    return row_to_node(row)


def load_attempt(connection: sqlite3.Connection, attempt_id: str) -> AttemptRow:
    """Load one attempt by id or refuse without exposing another project."""
    row = one(connection, SELECT_ATTEMPT, (attempt_id,))
    if row is None:
        missing("attempt", attempt_id, "attempt_id")
    attempt_key = _text(row[0], "attempt_id")
    node_id = _text(row[1], "node_id")
    attempt_no = row[2]
    if isinstance(attempt_no, bool) or not isinstance(attempt_no, int):
        raise sqlite3.IntegrityError("node_attempts.attempt_no must be an integer")
    status_text = _text(row[3], "status")
    try:
        status = AttemptStatus(status_text)
    except ValueError:
        raise sqlite3.IntegrityError(
            f"node_attempts.status has unknown value {status_text!r}",
        ) from None
    return AttemptRow(attempt_key, node_id, attempt_no, status)


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise sqlite3.IntegrityError(f"node_attempts.{field} must be non-empty text")
    return value


__all__ = ["AttemptRow", "load_attempt", "load_node"]
