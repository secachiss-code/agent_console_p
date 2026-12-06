"""Reset one unfinished L2 step inside the project writer (H21).

A step only becomes durable when H05 commits its block and replay receipt in
one transaction, so there is never a partially written committed block. The
temporary open-step context is derived from the committed chain and is not
stored. Resetting therefore revalidates the current attempt, the requested
cursor, and the live fence, discards the transient context, and returns the
same committed snapshot that begin would serve. No block and no receipt is
deleted or rewritten.
"""

from __future__ import annotations

import sqlite3
import time
from typing import NoReturn

from application.use_cases.begin_node_step_dto import OpenStep
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import L2StepCursor
from infrastructure.persistence.attempt_repository import read_attempt
from infrastructure.persistence.node_step_support import (
    live_lease,
    missing,
    require_current_attempt,
    scoped_node,
)


def reset_open_step(
    connection: sqlite3.Connection,
    project_id: str,
    attempt_id: str,
    cursor: L2StepCursor,
    fence: int,
) -> OpenStep:
    """Recheck one open cursor and return its committed snapshot unchanged."""
    attempt = read_attempt(connection, attempt_id)
    if attempt is None:
        missing("attempt", attempt_id, "attempt_id")
    node = scoped_node(connection, project_id, attempt.node_id)
    require_current_attempt(attempt, node)
    expected = attempt.get_cursor()
    if expected is None:
        _no_open_step(attempt_id)
    if cursor is not expected:
        _cursor_conflict(attempt_id, expected, cursor)
    lease = live_lease(
        attempt,
        node,
        fence,
        node.lease_tab_id,
        node.lease_boot_id,
        time.time(),
    )
    return OpenStep(
        project_id=project_id,
        plan_id=node.plan_id,
        node_id=node.node_id,
        node_key=node.node_key,
        attempt_id=attempt.attempt_id,
        attempt_no=attempt.attempt_no,
        max_attempts=node.max_attempts,
        cursor=expected,
        next_seq=len(attempt.blocks) + 1,
        revision=node.version,
        lease=lease,
        scope=node.paths,
        title=node.title,
        description=node.description,
        invariants="" if node.invariants is None else node.invariants,
        contract_sha256=attempt.contract_sha256,
    )


def _no_open_step(attempt_id: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Attempt '{attempt_id}' has no unfinished L2 step",
        hint="Open the next attempt before resetting a step",
        details={"check": "cursor", "attempt_id": attempt_id, "current_cursor": None},
    )


def _cursor_conflict(
    attempt_id: str,
    expected: L2StepCursor,
    requested: L2StepCursor,
) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=(
            f"Attempt '{attempt_id}' is at cursor '{expected.value}', not '{requested.value}'"
        ),
        hint="Open the current step before resetting it",
        details={
            "check": "cursor",
            "attempt_id": attempt_id,
            "current_cursor": expected.value,
            "requested_cursor": requested.value,
        },
    )


__all__ = ["reset_open_step"]
