"""Compatibility entry points for transports and the T11 command binding."""

from __future__ import annotations

from datetime import datetime

from application.use_cases.resolve_approval_base import _RuntimeBase
from application.use_cases.resolve_approval_checks import optional_now, principal_of
from application.use_cases.resolve_approval_context import require_text
from application.use_cases.resolve_approval_dto import ApprovalPending, ApprovalResult
from application.use_cases.resolve_approval_values import coerce_choice
from domain.enums.domain_enums import ApprovalDecision


class _CompatMixin(_RuntimeBase):
    async def resolve_once(
        self,
        first: object,
        second: object | None = None,
        third: object | None = None,
        fourth: object | None = None,
        *,
        principal: object | None = None,
        choice: ApprovalDecision | None = None,
        response: ApprovalDecision | None = None,
    ) -> ApprovalResult:
        """Support ``broker.resolve_once(approval_id, nonce, response)``."""
        if fourth is not None:
            return await self.resolve(
                principal_of(first),
                require_text(second, "approval_id"),
                require_text(third, "nonce"),
                coerce_choice(fourth),
            )
        if not isinstance(first, str) and hasattr(first, "approval_id"):
            params = first
            return await self.resolve(
                principal or principal_of(params),
                require_text(getattr(params, "approval_id", None), "approval_id"),
                require_text(getattr(params, "nonce", None), "nonce"),
                coerce_choice(choice or response or getattr(params, "decision", None)),
            )
        safe_id = require_text(first, "approval_id")
        safe_nonce = require_text(second, "nonce")
        chosen = coerce_choice(choice or response or third)
        return await self.resolve(
            principal or self._principal_for(safe_id),
            safe_id,
            safe_nonce,
            chosen,
        )

    async def expire(
        self,
        *,
        now_ms: int | None = None,
        at: datetime | int | None = None,
        approval_id: str | None = None,
    ) -> tuple[ApprovalResult, ...]:
        """Settle every due watcher through the same terminal CAS."""
        now = optional_now(now_ms, at, self._clock)
        if approval_id is not None:
            entry = self._entry_for(approval_id)
            selected = () if entry is None else (entry,)
        else:
            selected = tuple(
                entry for entry in self._entries.values() if entry.pending.deadline_epoch_ms <= now
            )
        results: list[ApprovalResult] = []
        for entry in selected:
            results.append(await self._timeout_entry(entry, now_ms=now, reason="expired"))
        return tuple(results)

    async def expire_due(
        self,
        *,
        now_ms: int | None = None,
        at: datetime | int | None = None,
        approval_id: str | None = None,
    ) -> tuple[ApprovalResult, ...]:
        return await self.expire(now_ms=now_ms, at=at, approval_id=approval_id)

    def detach_waiter(self, approval_id: str) -> None:
        """Compatibility hook for transports that already decrement their wait."""
        entry = self._entries.get(approval_id)
        if entry is not None:
            entry.waiters = max(0, entry.waiters - 1)

    def result_for(self, approval_id: str) -> ApprovalResult | None:
        return self._results.get(approval_id)

    def pending_for(self, approval_id: str) -> ApprovalPending | None:
        entry = self._entries.get(approval_id)
        return None if entry is None else entry.pending


__all__ = ["_CompatMixin"]
