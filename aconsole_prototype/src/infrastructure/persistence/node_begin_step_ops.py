"""Read one live L2 open step inside the project writer (H20).

The attempt chain is rebuilt by D20, the node is resolved through the project
scope, and the live lease is checked against the same fence, tab, boot, and
expiry that a submit would require. The cursor is derived from committed
blocks, so a restart can never serve a stale step. Nothing is written here.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.begin_node_step_dto import OpenStep
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.attempt_repository import read_attempt
from infrastructure.persistence.node_step_support import (
    live_lease,
    missing,
    require_current_attempt,
    scoped_node,
)


def open_node_step(
    connection: sqlite3.Connection,
    project_id: str,
    node_id: str,
    attempt_id: str,
    fence: int,
    tab_id: str,
    boot_id: str | None,
    now: float,
) -> OpenStep:
    """Return the current cursor and scoped snapshot, or raise a typed refusal."""
    attempt = read_attempt(connection, attempt_id)
    if attempt is None:
        missing("attempt", attempt_id, "attempt_id")
    node = scoped_node(connection, project_id, node_id)
    if attempt.node_id != node.node_id:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"attempt '{attempt_id}' belongs to another node",
            details={
                "check": "attempt_scope",
                "attempt_id": attempt_id,
                "attempt_node_id": attempt.node_id,
                "node_id": node.node_id,
            },
        )
    require_current_attempt(attempt, node)
    lease = live_lease(attempt, node, fence, tab_id, boot_id, now)
    return OpenStep(
        project_id=project_id,
        plan_id=node.plan_id,
        node_id=node.node_id,
        node_key=node.node_key,
        attempt_id=attempt.attempt_id,
        attempt_no=attempt.attempt_no,
        max_attempts=node.max_attempts,
        cursor=attempt.get_cursor(),
        next_seq=len(attempt.blocks) + 1,
        revision=node.version,
        lease=lease,
        scope=node.paths,
        title=node.title,
        description=node.description,
        invariants="" if node.invariants is None else node.invariants,
        contract_sha256=attempt.contract_sha256,
    )


__all__ = ["open_node_step"]
