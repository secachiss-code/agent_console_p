"""Hand one blocked attempt to the operator through the plan inbox (H22).

``EscalateNode`` is the application boundary for ``node_escalate``. It checks
the authenticated project, the node and attempt identities, and the reason
before the scoped writer is called. The writer resolves the node inside the
project, verifies that the attempt belongs to it, derives a stable key from
``(node, attempt, reason)``, and inserts one ``plan_inbox`` row.

The command deliberately does not change the node or attempt status. It only
records that the operator is needed, so every recovery path (H06 acceptCommit
and H07 replaceNode) remains available with exactly the state the executor saw.
A repeated or concurrent signal returns the already stored item, never a second
row.
"""

from __future__ import annotations

from typing import final

from application.use_cases.escalate_node_dto import InboxItem
from application.use_cases.escalate_node_protocol import (
    EscalateNodeUnitOfWork,
    Principal,
)
from application.use_cases.escalate_node_validation import (
    authorize_project,
    validated_attempt_id,
    validated_node_id,
    validated_reason,
)
from domain.enums.domain_enums import EscalationReason


@final
class EscalateNode:
    """Validate one escalation, then let the scoped writer record it once."""

    def __init__(self, uow: EscalateNodeUnitOfWork) -> None:
        self._uow: EscalateNodeUnitOfWork = uow

    async def escalate(
        self,
        principal: Principal,
        node_id: str,
        attempt_id: str,
        reason: EscalationReason | str,
    ) -> InboxItem:
        """Record one operator request for ``node_id``/``attempt_id``."""
        safe_node = validated_node_id(node_id)
        safe_attempt = validated_attempt_id(attempt_id)
        safe_reason = validated_reason(reason)
        authorize_project(principal, self._uow.project_id)
        return await self._uow.add_plan_inbox_once(
            safe_node,
            safe_attempt,
            safe_reason,
        )

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        attempt_id: str,
        reason: EscalationReason | str,
    ) -> InboxItem:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.escalate(principal, node_id, attempt_id, reason)

    async def escalate_node(
        self,
        principal: Principal,
        node_id: str,
        attempt_id: str,
        reason: EscalationReason | str,
    ) -> InboxItem:
        """Alias matching the target-file command name."""
        return await self.escalate(principal, node_id, attempt_id, reason)


async def escalate(
    principal: Principal,
    node_id: str,
    attempt_id: str,
    reason: EscalationReason | str,
    *,
    uow: EscalateNodeUnitOfWork,
) -> InboxItem:
    """Module-level form of :meth:`EscalateNode.escalate`."""
    return await EscalateNode(uow).escalate(principal, node_id, attempt_id, reason)


async def escalate_node(
    principal: Principal,
    node_id: str,
    attempt_id: str,
    reason: EscalationReason | str,
    *,
    uow: EscalateNodeUnitOfWork,
) -> InboxItem:
    """Module-level alias matching the target-file command name."""
    return await escalate(
        principal,
        node_id,
        attempt_id,
        reason,
        uow=uow,
    )


__all__ = [
    "EscalateNode",
    "EscalateNodeUnitOfWork",
    "EscalationReason",
    "InboxItem",
    "Principal",
    "escalate",
    "escalate_node",
]
