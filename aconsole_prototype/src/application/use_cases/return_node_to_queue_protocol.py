"""Ports used by the H17 return-to-queue command."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.return_node_to_queue_dto import NodeSnapshot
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


class ReturnNodeToQueueUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def return_to_queue(
        self,
        node_id: str,
        expected_version: int,
        actor: ActorRole,
    ) -> NodeSnapshot:
        """Return one node to PENDING and revoke its execution right."""
        ...


__all__ = ["Principal", "ReturnNodeToQueueUnitOfWork"]
