"""Build the public snapshot for one committed H19 verification approval."""

from __future__ import annotations

from application.use_cases.approve_verifying_dto import NodeSnapshot
from domain.entities.plan_node import PlanNode
from domain.enums.domain_enums import NodeStatus
from infrastructure.persistence.node_approve_dto import ScopedReceipt


def snapshot(
    node: PlanNode,
    previous_status: NodeStatus,
    receipt: ScopedReceipt,
    expected_hash: str,
) -> NodeSnapshot:
    """Return the committed node row plus the receipt evidence that matched."""
    return NodeSnapshot(
        node_id=node.node_id,
        node_key=node.node_key,
        status=node.status,
        fence=node.fence,
        plan_id=node.plan_id,
        previous_status=previous_status,
        attempts_used=node.attempts_used,
        max_attempts=node.max_attempts,
        version=node.version,
        lease_id=node.lease_id,
        lease_tab_id=node.lease_tab_id,
        lease_boot_id=node.lease_boot_id,
        lease_expires_at=node.lease_expires_at,
        receipt_id=receipt.receipt_id,
        expected_hash=expected_hash,
        receipt_state_hash=receipt.state_hash,
        receipt_tier=receipt.tier,
        attempt_id=receipt.attempt_id,
        updated_at_epoch_ms=node.updated_at_epoch_ms,
    )


__all__ = ["snapshot"]
