"""Shared-future waiting and the one-shot terminal decision for T07."""

from __future__ import annotations

import asyncio
from typing import override

from application.use_cases.resolve_approval_base import _RuntimeBase
from application.use_cases.resolve_approval_checks import (
    actual_choice,
    approval_id_of,
    authorize_entry,
    authorize_result,
    expired_result,
    not_found,
)
from application.use_cases.resolve_approval_context import require_text
from application.use_cases.resolve_approval_dto import ApprovalResult
from application.use_cases.resolve_approval_values import clock_now_ms, coerce_choice
from domain.enums.domain_enums import ApprovalDecision


class _FlowMixin(_RuntimeBase):
    async def wait(
        self,
        principal: object | str | None,
        approval_id: str | None = None,
        nonce: str | None = None,
        *,
        digest: str = "",
        event_id: str = "",
    ) -> ApprovalResult:
        """Attach one HTTP waiter to the shared future without owning it."""
        safe_id = approval_id_of(principal, approval_id)
        entry = self._entry_for(safe_id)
        cached = self._results.get(safe_id)
        if entry is None:
            if cached is not None:
                authorize_result(cached, principal, nonce, digest, event_id)
                return cached.as_existing()
            raise not_found(safe_id)
        authorize_entry(entry, principal, nonce, digest, event_id)
        future = entry.ensure_loop_state()
        self._ensure_watcher(entry)
        entry.waiters += 1
        try:
            return await asyncio.shield(future)
        finally:
            entry.waiters = max(0, entry.waiters - 1)
            if entry.waiters == 0 and not future.done():
                self._spawn(self._timeout_entry(entry, now_ms=None, reason="last_waiter"))

    async def hold(
        self,
        principal: object | str | None,
        approval_id: str | None = None,
        nonce: str | None = None,
        *,
        digest: str = "",
        event_id: str = "",
    ) -> ApprovalResult:
        return await self.wait(principal, approval_id, nonce, digest=digest, event_id=event_id)

    async def await_decision(
        self,
        principal: object | str | None,
        approval_id: str | None = None,
        nonce: str | None = None,
        *,
        digest: str = "",
        event_id: str = "",
    ) -> ApprovalResult:
        return await self.wait(principal, approval_id, nonce, digest=digest, event_id=event_id)

    @override
    async def resolve(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
        choice: ApprovalDecision,
    ) -> ApprovalResult:
        """Apply ``choice`` once, or return the outcome that already won."""
        safe_id = require_text(approval_id, "approval_id")
        safe_nonce = require_text(nonce, "nonce")
        chosen = coerce_choice(choice)
        entry = self._entry_for(safe_id)
        cached = self._results.get(safe_id)
        if entry is None:
            if cached is not None:
                authorize_result(cached, principal, safe_nonce)
                return cached.as_existing()
            return await self._resolve_ephemeral(principal, safe_id, safe_nonce, chosen)
        authorize_entry(entry, principal, safe_nonce)
        if cached is not None:
            return cached.as_existing()
        future = entry.ensure_loop_state()
        del future
        lock = entry.lock
        if lock is None:
            raise RuntimeError("approval entry lock is not initialized")
        self._ensure_watcher(entry)
        async with lock:
            if entry.terminal is not None:
                return entry.terminal.as_existing()
            now_ms = clock_now_ms(self._clock)
            actual = actual_choice(entry.pending, chosen, now_ms)
            result = await self._write(entry.pending, actual, now_ms)
            if result.expired and result.pending and actual is not ApprovalDecision.TIMEOUT:
                actual = ApprovalDecision.TIMEOUT
                result = await self._write(entry.pending, actual, now_ms)
            if actual is ApprovalDecision.TIMEOUT and result.pending and not result.existing:
                result = expired_result(entry.pending, result, now_ms)
            await self._settle(entry, result)
            return result

    async def execute(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
        choice: ApprovalDecision,
    ) -> ApprovalResult:
        return await self.resolve(principal, approval_id, nonce, choice)

    async def decide(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
        choice: ApprovalDecision,
    ) -> ApprovalResult:
        return await self.resolve(principal, approval_id, nonce, choice)

    async def release(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
    ) -> ApprovalResult:
        """Release one live approval to the native CLI."""
        return await self.resolve(
            principal,
            approval_id,
            nonce,
            ApprovalDecision.RELEASE_TO_NATIVE,
        )

    async def release_to_native(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
    ) -> ApprovalResult:
        return await self.release(principal, approval_id, nonce)


__all__ = ["_FlowMixin"]
