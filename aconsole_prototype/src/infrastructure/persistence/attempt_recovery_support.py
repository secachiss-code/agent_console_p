"""Row parsing and node transition helpers for the H08 boot recovery.

The helpers keep the conditional node UPDATE and its domain transition
separate from the attempt batch in ``attempt_recovery_ops``. The caller owns
the writer transaction; a missing version or stale-boot predicate raises an
integrity error instead of silently leaving a mixed recovery.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import ActorRole, NodeStatus
from infrastructure.persistence import plan_validation as _pv
from infrastructure.persistence.attempt_recovery_sql import RETURN_STALE_NODE

_ACTIVE_NODE_STATUSES = (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING)


@dataclass(frozen=True, slots=True)
class StaleAttempt:
    """One running attempt whose node lease belongs to a previous boot."""

    attempt_id: str
    node_id: str
    node_key: str
    attempt_no: int
    plan_id: str
    status: NodeStatus
    lease_id: str | None
    lease_tab_id: str | None
    lease_boot_id: str | None
    fence: int
    attempts_used: int
    max_attempts: int
    version: int


def parse_stale_attempt(row: tuple[object, ...]) -> StaleAttempt:
    """Validate one joined attempt/node row from the recovery query."""
    if len(row) != 13:
        raise sqlite3.IntegrityError(
            "stale attempt row has an unexpected shape",
        )
    return StaleAttempt(
        attempt_id=_pv.required_text(row[0], "attempt_id"),
        node_id=_pv.required_text(row[1], "node_id"),
        attempt_no=_pv.integer(row[2], "attempt_no"),
        plan_id=_pv.required_text(row[3], "plan_id"),
        node_key=_pv.required_text(row[4], "node_key"),
        status=_pv.status(row[5]),
        lease_id=_pv.optional_text(row[6], "lease_id"),
        lease_tab_id=_pv.optional_text(row[7], "lease_tab_id"),
        lease_boot_id=_pv.optional_text(row[8], "lease_boot_id"),
        fence=_pv.integer(row[9], "fence"),
        attempts_used=_pv.integer(row[10], "attempts_used"),
        max_attempts=_pv.integer(row[11], "max_attempts"),
        version=_pv.integer(row[12], "version"),
    )


def recovered_status(item: StaleAttempt) -> NodeStatus:
    """Return the status committed by the domain transition for this node."""
    if item.status not in _ACTIVE_NODE_STATUSES:
        return item.status
    if item.attempts_used >= item.max_attempts:
        return NodeStatus.BLOCKED
    return NodeStatus.PENDING


def return_stale_node(
    connection: sqlite3.Connection,
    item: StaleAttempt,
    boot_id: str,
    stamp: int,
) -> None:
    """Apply the domain return transition and clear the stale lease."""
    node = _node(item)
    _expire_claim(node)
    cursor = connection.execute(
        RETURN_STALE_NODE,
        (
            node.status.value,
            stamp,
            item.node_id,
            item.plan_id,
            item.version,
            boot_id,
        ),
    )
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    if changed != 1:
        raise sqlite3.IntegrityError(
            f"stale node '{item.node_id}' changed during boot recovery",
        )


def _expire_claim(node: PlanNode) -> None:
    """Apply the domain failure/return transition, then revoke the lease."""
    if node.status in _ACTIVE_NODE_STATUSES:
        has_budget = node.attempts_used < node.max_attempts
        node.handle_blast_verdict(False)
        if has_budget:
            node.return_to_queue(ActorRole.HUMAN)
    node.lease_id = None
    node.lease_tab_id = None
    node.lease_boot_id = None
    node.lease_expires_at = 0.0


def _node(item: StaleAttempt) -> PlanNode:
    return PlanNode(
        node_id=item.node_id,
        plan_id=item.plan_id,
        node_key=item.node_key,
        level=1,
        paths=(),
        status=item.status,
        attempts_used=item.attempts_used,
        max_attempts=item.max_attempts,
        lease_id=item.lease_id,
        fence=item.fence,
        lease_tab_id=item.lease_tab_id,
        lease_boot_id=item.lease_boot_id,
    )


__all__ = [
    "StaleAttempt",
    "parse_stale_attempt",
    "recovered_status",
    "return_stale_node",
]
