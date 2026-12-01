"""Ports used by the H24 draft plan save."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.draft_graph_dto import DraftEdge, DraftNode, DraftReceipt


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may mutate."""
        ...

    @property
    def actor_id(self) -> str:
        """The stable author id used by the idempotent replay scope."""
        ...


class SaveDraftUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def save_draft_if_current(
        self,
        plan_id: str,
        expected_revision: int,
        nodes: tuple[DraftNode, ...],
        edges: tuple[DraftEdge, ...],
        *,
        request_id: str,
        request_digest: str,
        actor_id: str,
    ) -> DraftReceipt:
        """Replay or commit one graph only while the draft revision matches."""
        ...


__all__ = ["Principal", "SaveDraftUnitOfWork"]
