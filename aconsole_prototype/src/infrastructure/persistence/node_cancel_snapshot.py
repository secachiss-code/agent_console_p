"""Build the public snapshot for one committed H18 cancellation."""

from __future__ import annotations

from application.use_cases.cancel_node_dto import NodeSnapshot
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_node import PlanNode


def snapshot(
    plan: PlanAggregate,
    node: PlanNode,
    previous_fence: int,
    released_attempt_ids: tuple[str, ...],
    *,
    changed: bool = True,
    replayed: bool = False,
) -> NodeSnapshot:
    """Return the committed node row plus the retired fence and attempts."""
    return NodeSnapshot(
        node_id=node.node_id,
        node_key=node.node_key,
        status=node.status,
        fence=node.fence,
        plan_id=plan.plan_id,
        previous_fence=previous_fence,
        attempts_used=node.attempts_used,
        max_attempts=node.max_attempts,
        version=node.version,
        lease_id=node.lease_id,
        lease_tab_id=node.lease_tab_id,
        lease_boot_id=node.lease_boot_id,
        lease_expires_at=node.lease_expires_at,
        released_attempt_ids=released_attempt_ids,
        updated_at_epoch_ms=node.updated_at_epoch_ms,
        changed=changed,
        replayed=replayed,
    )


__all__ = ["snapshot"]
