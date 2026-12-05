"""Ports used by the H06 manual accepted recovery."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.recover_node_dto import RecoveryReceipt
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


class RecoverNodeUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def accept_commit(
        self,
        node_id: str,
        commit_oid: str,
        report_ref: str,
        actor: ActorRole,
    ) -> RecoveryReceipt:
        """Recheck, accept, and audit one exhausted node in a writer transaction."""
        ...


__all__ = ["Principal", "RecoverNodeUnitOfWork"]
