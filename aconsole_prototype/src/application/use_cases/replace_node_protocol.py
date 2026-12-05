"""Ports used by the H07 atomic node replacement."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.draft_graph_dto import DraftNode
from application.use_cases.replace_node_dto import ReplacementReceipt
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


class ReplaceNodeUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def replace_node(
        self,
        old_id: str,
        replacement: DraftNode,
        actor: ActorRole,
    ) -> ReplacementReceipt:
        """Create the replacement, rewire edges, and retire the old node."""
        ...


__all__ = ["Principal", "ReplaceNodeUnitOfWork"]
