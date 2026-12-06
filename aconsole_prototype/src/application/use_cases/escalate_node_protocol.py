"""Ports used by the H22 blocked-work escalation."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.escalate_node_dto import InboxItem
from domain.enums.domain_enums import EscalationReason


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project this caller may escalate inside."""
        ...


class EscalateNodeUnitOfWork(Protocol):
    """A unit of work already scoped to one project's published writer."""

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def add_plan_inbox_once(
        self,
        node_id: str,
        attempt_id: str,
        reason: EscalationReason | str,
    ) -> InboxItem:
        """Store one stable inbox note, or return the row already stored."""
        ...


__all__ = ["EscalateNodeUnitOfWork", "Principal"]
