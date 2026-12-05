"""Return one eligible plan node to the ready queue.

``ReturnNodeToQueue`` is the application boundary for H17. It checks the
authenticated project, the confirmed HUMAN actor, the node identity, and the
expected row version before the writer is called. The scoped unit of work
reloads the node inside the writer transaction, applies
:meth:`PlanNode.return_to_queue` for an eligible status with attempt budget
left, detaches the current running attempt, clears every lease column, and
advances the fence so a delayed heartbeat or L2 submission cannot use the
previous execution right. Exhaustion stays on the manual recovery path: a node
whose attempt budget is spent is refused before any row changes.
"""

from __future__ import annotations

from typing import final

from application.use_cases.return_node_to_queue_dto import NodeSnapshot
from application.use_cases.return_node_to_queue_protocol import (
    Principal,
    ReturnNodeToQueueUnitOfWork,
)
from application.use_cases.return_node_to_queue_validation import (
    authorize_project,
    confirmed_human,
    validated_expected_version,
    validated_node_id,
)


@final
class ReturnNodeToQueue:
    """Validate one operator request, then let the scoped writer commit it."""

    def __init__(self, uow: ReturnNodeToQueueUnitOfWork) -> None:
        self._uow: ReturnNodeToQueueUnitOfWork = uow

    async def return_to_queue(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
    ) -> NodeSnapshot:
        """Return ``node_id`` to PENDING and report its committed snapshot."""
        safe_node = validated_node_id(node_id)
        safe_version = validated_expected_version(expected_version)
        authorize_project(principal, self._uow.project_id)
        actor = confirmed_human(principal)
        return await self._uow.return_to_queue(safe_node, safe_version, actor)

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
    ) -> NodeSnapshot:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.return_to_queue(principal, node_id, expected_version)

    async def return_node_to_queue(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
    ) -> NodeSnapshot:
        """Alias used by command bindings that name the target file explicitly."""
        return await self.return_to_queue(principal, node_id, expected_version)


async def return_to_queue(
    principal: Principal,
    node_id: str,
    expected_version: int,
    *,
    uow: ReturnNodeToQueueUnitOfWork,
) -> NodeSnapshot:
    """Module-level form of :meth:`ReturnNodeToQueue.return_to_queue`."""
    return await ReturnNodeToQueue(uow).return_to_queue(
        principal,
        node_id,
        expected_version,
    )


async def return_node_to_queue(
    principal: Principal,
    node_id: str,
    expected_version: int,
    *,
    uow: ReturnNodeToQueueUnitOfWork,
) -> NodeSnapshot:
    """Module-level alias matching the target-file command name."""
    return await return_to_queue(
        principal,
        node_id,
        expected_version,
        uow=uow,
    )


__all__ = [
    "NodeSnapshot",
    "Principal",
    "ReturnNodeToQueue",
    "ReturnNodeToQueueUnitOfWork",
    "return_node_to_queue",
    "return_to_queue",
]
