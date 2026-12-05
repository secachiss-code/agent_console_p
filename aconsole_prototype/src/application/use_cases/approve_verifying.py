"""Approve a VERIFYING node only with its matching passing gate receipt.

``ApproveVerifying`` is the application boundary for H19. It checks the
authenticated project, the confirmed HUMAN actor, the node identity, the
receipt identity, and the expected state hash before the writer is called. The
scoped unit of work reloads the node, the current attempt, and the receipt
inside one writer transaction.

A receipt confirms the verification only when all of the following hold:

* it belongs to this project and this node;
* it is a passing Tier 2 Gate Blast receipt;
* its ``state_hash`` equals the operator's ``expected_hash``;
* its ``attempt_id`` is the node's current attempt.

A receipt from an earlier attempt therefore never resumes an old execution.
The committed transition calls :meth:`PlanNode.approve_verifying`, so the FSM
and the HUMAN role are enforced by the domain method as well as by the writer.
"""

from __future__ import annotations

from typing import final

from application.use_cases.approve_verifying_dto import NodeSnapshot
from application.use_cases.approve_verifying_protocol import (
    ApproveVerifyingUnitOfWork,
    Principal,
)
from application.use_cases.approve_verifying_validation import (
    authorize_project,
    confirmed_human,
    validated_expected_hash,
    validated_node_id,
    validated_receipt_id,
)


@final
class ApproveVerifying:
    """Validate one operator approval, then let the scoped writer commit it."""

    def __init__(self, uow: ApproveVerifyingUnitOfWork) -> None:
        self._uow: ApproveVerifyingUnitOfWork = uow

    async def approve(
        self,
        principal: Principal,
        node_id: str,
        receipt_id: str,
        expected_hash: str,
    ) -> NodeSnapshot:
        """Approve ``node_id`` with ``receipt_id`` and report its snapshot."""
        safe_node = validated_node_id(node_id)
        safe_receipt = validated_receipt_id(receipt_id)
        safe_hash = validated_expected_hash(expected_hash)
        authorize_project(principal, self._uow.project_id)
        actor = confirmed_human(principal)
        return await self._uow.approve(
            safe_node,
            safe_receipt,
            safe_hash,
            actor,
        )

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        receipt_id: str,
        expected_hash: str,
    ) -> NodeSnapshot:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.approve(principal, node_id, receipt_id, expected_hash)

    async def approve_verifying(
        self,
        principal: Principal,
        node_id: str,
        receipt_id: str,
        expected_hash: str,
    ) -> NodeSnapshot:
        """Alias used by command bindings that name the target file explicitly."""
        return await self.approve(principal, node_id, receipt_id, expected_hash)


async def approve(
    principal: Principal,
    node_id: str,
    receipt_id: str,
    expected_hash: str,
    *,
    uow: ApproveVerifyingUnitOfWork,
) -> NodeSnapshot:
    """Module-level form of :meth:`ApproveVerifying.approve`."""
    return await ApproveVerifying(uow).approve(
        principal,
        node_id,
        receipt_id,
        expected_hash,
    )


async def approve_verifying(
    principal: Principal,
    node_id: str,
    receipt_id: str,
    expected_hash: str,
    *,
    uow: ApproveVerifyingUnitOfWork,
) -> NodeSnapshot:
    """Module-level alias matching the target-file command name."""
    return await approve(
        principal,
        node_id,
        receipt_id,
        expected_hash,
        uow=uow,
    )


__all__ = [
    "ApproveVerifying",
    "ApproveVerifyingUnitOfWork",
    "NodeSnapshot",
    "Principal",
    "approve",
    "approve_verifying",
]
