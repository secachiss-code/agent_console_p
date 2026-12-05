"""Ports used by the H19 verification approval command."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.approve_verifying_dto import NodeSnapshot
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


class ApproveVerifyingUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def approve(
        self,
        node_id: str,
        receipt_id: str,
        expected_hash: str,
        actor: ActorRole,
    ) -> NodeSnapshot:
        """Approve one VERIFYING node with its matching passing receipt."""
        ...


__all__ = ["ApproveVerifyingUnitOfWork", "Principal"]
