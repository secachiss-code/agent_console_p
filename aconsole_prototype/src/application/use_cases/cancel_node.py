"""Cancel one plan node and revoke its live lease.

``CancelNode`` is the application boundary for H18. It checks the authenticated
project, the confirmed HUMAN actor, the node identity, and the expected row
version before the writer is called. The scoped unit of work reloads the node
inside the writer transaction, applies :meth:`PlanNode.cancel` for a
non-terminal status, abandons the running attempt, clears every lease column,
and advances the fence so a delayed heartbeat or L2 submission cannot use the
previous execution right. A durable audit row makes a repeated cancellation a
replay: it returns the first snapshot without writing a second audit.

The optional publisher runs only after the writer committed and only for the
first transition, so an external worker is never stopped for a replay.
"""

from __future__ import annotations

from typing import final

from application.use_cases.cancel_node_dto import NodeSnapshot
from application.use_cases.cancel_node_protocol import (
    CancelNodePublisher,
    CancelNodeUnitOfWork,
    Principal,
)
from application.use_cases.cancel_node_validation import (
    authorize_project,
    confirmed_human,
    validated_expected_version,
    validated_node_id,
)


@final
class CancelNode:
    """Validate one operator request, then let the scoped writer commit it."""

    def __init__(
        self,
        uow: CancelNodeUnitOfWork,
        publisher: CancelNodePublisher | None = None,
    ) -> None:
        self._uow: CancelNodeUnitOfWork = uow
        self._publisher: CancelNodePublisher | None = publisher

    async def cancel(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
    ) -> NodeSnapshot:
        """Cancel ``node_id`` and report its committed snapshot."""
        safe_node = validated_node_id(node_id)
        safe_version = validated_expected_version(expected_version)
        authorize_project(principal, self._uow.project_id)
        actor = confirmed_human(principal)
        snapshot = await self._uow.cancel(safe_node, safe_version, actor)
        if snapshot.changed and self._publisher is not None:
            await self._publisher.node_cancelled(snapshot)
        return snapshot

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
    ) -> NodeSnapshot:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.cancel(principal, node_id, expected_version)

    async def cancel_node(
        self,
        principal: Principal,
        node_id: str,
        expected_version: int,
    ) -> NodeSnapshot:
        """Alias used by command bindings that name the target file explicitly."""
        return await self.cancel(principal, node_id, expected_version)


async def cancel(
    principal: Principal,
    node_id: str,
    expected_version: int,
    *,
    uow: CancelNodeUnitOfWork,
    publisher: CancelNodePublisher | None = None,
) -> NodeSnapshot:
    """Module-level form of :meth:`CancelNode.cancel`."""
    return await CancelNode(uow, publisher).cancel(
        principal,
        node_id,
        expected_version,
    )


async def cancel_node(
    principal: Principal,
    node_id: str,
    expected_version: int,
    *,
    uow: CancelNodeUnitOfWork,
    publisher: CancelNodePublisher | None = None,
) -> NodeSnapshot:
    """Module-level alias matching the target-file command name."""
    return await cancel(
        principal,
        node_id,
        expected_version,
        uow=uow,
        publisher=publisher,
    )


__all__ = [
    "CancelNode",
    "CancelNodePublisher",
    "CancelNodeUnitOfWork",
    "NodeSnapshot",
    "Principal",
    "cancel",
    "cancel_node",
]
