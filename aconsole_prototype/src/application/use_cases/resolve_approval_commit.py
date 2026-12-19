"""Commit, publish, and waiter distribution for one T07 decision."""

from __future__ import annotations

from dataclasses import replace
from typing import override

from application.use_cases.resolve_approval_base import _RuntimeBase
from application.use_cases.resolve_approval_checks import expired_result
from application.use_cases.resolve_approval_dto import ApprovalPending, ApprovalResult
from application.use_cases.resolve_approval_types import _ContextPrincipal, _Entry
from application.use_cases.resolve_approval_values import clock_now_ms, field_text
from application.use_cases.resolve_approval_writer import (
    invoke_publisher,
    invoke_writer,
    result_from_writer,
)
from domain.enums.domain_enums import ApprovalDecision


class _CommitMixin(_RuntimeBase):
    @override
    async def _resolve_ephemeral(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
        choice: ApprovalDecision,
    ) -> ApprovalResult:
        context = _ContextPrincipal(
            project_id=field_text(principal, ("project_id",)),
            session_id=field_text(principal, ("session_id",)),
            tab_id=field_text(principal, ("tab_id",)),
        )
        now = clock_now_ms(self._clock)
        pending = ApprovalPending(
            approval_id=approval_id,
            nonce=nonce,
            project_id=context.project_id,
            session_id=context.session_id,
            tab_id=context.tab_id,
            event_id=approval_id,
            created_at_epoch_ms=now,
        )
        result = await self._write(pending, choice, now)
        if result.applied and not result.existing:
            await self._publish(result)
        self._results[approval_id] = result
        return result

    @override
    async def _timeout_entry(
        self,
        entry: _Entry,
        *,
        now_ms: int | None,
        reason: str,
    ) -> ApprovalResult:
        future = entry.ensure_loop_state()
        lock = entry.lock
        if lock is None:
            raise RuntimeError("approval entry lock is not initialized")
        async with lock:
            if entry.terminal is not None:
                return entry.terminal
            now = clock_now_ms(self._clock) if now_ms is None else now_ms
            result = await self._write(entry.pending, ApprovalDecision.TIMEOUT, now)
            if result.pending and not result.existing:
                result = expired_result(entry.pending, result, now)
            result = _with_reason(result, reason)
            await self._settle(entry, result)
            if not future.done():
                future.set_result(result)
            return result

    @override
    async def _write(
        self,
        pending: ApprovalPending,
        choice: ApprovalDecision,
        now_ms: int,
    ) -> ApprovalResult:
        value = await invoke_writer(
            self._writer,
            project_id=pending.project_id,
            session_id=pending.session_id,
            tab_id=pending.tab_id,
            event_id=pending.event_id,
            approval_id=pending.approval_id,
            nonce=pending.nonce,
            decision=choice,
            now_ms=now_ms,
        )
        return result_from_writer(
            value,
            pending=pending,
            choice=choice,
            now_ms=now_ms,
        )

    @override
    async def _settle(self, entry: _Entry, result: ApprovalResult) -> None:
        entry.terminal = result
        entry.cancel_timer()
        self._results[result.approval_id] = result
        if result.applied and not result.existing:
            await self._publish(result)
        future = entry.future
        if future is not None and not future.done():
            future.set_result(result)
        self._drop(entry)

    @override
    async def _publish(self, result: ApprovalResult) -> None:
        await invoke_publisher(self._publisher, result)
        if self._audit is not None and self._audit is not self._publisher:
            await invoke_publisher(self._audit, result)


def _with_reason(result: ApprovalResult, reason: str) -> ApprovalResult:
    if result.reason:
        return result
    return replace(result, reason=reason)


__all__ = ["_CommitMixin"]
