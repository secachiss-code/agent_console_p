"""Ports used by the T10 session approval rule boundary."""

from __future__ import annotations

from typing import Protocol

from application.use_cases.apply_session_approval_rule_dto import ApprovalRule, Scope


class SessionApprovalRuleRepository(Protocol):
    """Durable rules of one confirmed session, shared with W22."""

    def list_rules(self, session_id: str) -> tuple[ApprovalRule, ...]:
        """Return every remembered rule of ``session_id``."""
        ...

    def remove_rule(self, session_id: str, rule_id: str) -> bool:
        """Remove one rule only inside ``session_id``; return whether it existed."""
        ...


__all__ = ["ApprovalRule", "Scope", "SessionApprovalRuleRepository"]
