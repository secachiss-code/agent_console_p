"""Ports used by the H18 node cancellation command."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.cancel_node_dto import NodeSnapshot
from domain.enums.domain_enums import ActorRole


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def actor(self) -> ActorRole:
        """The effective domain role of the caller."""
        ...


class CancelNodeUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def cancel(
        self,
        node_id: str,
        expected_version: int,
        actor: ActorRole,
    ) -> NodeSnapshot:
        """Cancel one node and revoke its live execution right."""
        ...


class CancelNodePublisher(Protocol):
    """A post-commit port that stops work outside the database."""

    async def node_cancelled(self, snapshot: NodeSnapshot) -> None:
        """Publish one committed cancellation and stop its worker."""
        ...


__all__ = [
    "CancelNodePublisher",
    "CancelNodeUnitOfWork",
    "Principal",
]
