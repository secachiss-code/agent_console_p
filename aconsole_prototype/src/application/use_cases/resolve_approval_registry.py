"""Pending-card registry, indexes, and deadline watchers for T07."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import replace
from typing import override

from application.use_cases.resolve_approval_base import _RuntimeBase
from application.use_cases.resolve_approval_checks import failed_result, running_loop
from application.use_cases.resolve_approval_context import require_text
from application.use_cases.resolve_approval_dto import ApprovalPending, ApprovalResult
from application.use_cases.resolve_approval_types import (
    _CallableViews,
    _ContextPrincipal,
    _Entry,
)
from application.use_cases.resolve_approval_values import clock_now_ms, pending_from
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


class _RegistryMixin(_RuntimeBase):
    @property
    def pending_count(self) -> int:
        return len(self._entries)

    @property
    def pending_views(self) -> tuple[ApprovalPending, ...]:
        return _CallableViews(entry.pending for entry in self._entries.values())

    @property
    def pending_ids(self) -> tuple[str, ...]:
        return tuple(self._entries)

    @property
    def watcher_count(self) -> int:
        return sum(1 for entry in self._entries.values() if entry.timer is not None)

    def register(self, card: object, *, now_ms: int | None = None) -> ApprovalPending:
        """Index one pending card by session, tab, and event."""
        del now_ms
        item = pending_from(card, hold_ms=self._hold_ms)
        _ = require_text(item.approval_id, "approval_id")
        _ = require_text(item.nonce, "nonce")
        item = replace(item, event_id=item.event_id or item.approval_id)
        existing = self._entries.get(item.approval_id)
        if existing is not None:
            stored = existing.pending
            if (
                stored.nonce != item.nonce
                or stored.session_id != item.session_id
                or stored.tab_id != item.tab_id
                or stored.event_id != item.event_id
                or stored.input_sha256 != item.input_sha256
            ):
                raise _context_conflict()
            return stored
        if item.approval_id in self._results:
            return item
        keyed = self._by_key.get(item.key)
        if keyed is not None and keyed != item.approval_id:
            stored = self._entries.get(keyed)
            if stored is not None and _same_identity(stored.pending, item):
                return stored.pending
            raise _context_conflict()
        nonce_key = (item.session_id, item.nonce)
        owned = self._by_nonce.get(nonce_key)
        if owned is not None and owned != item.approval_id:
            stored = self._entries.get(owned)
            if stored is not None and _same_identity(stored.pending, item):
                return stored.pending
            raise _context_conflict()
        entry = _Entry(item)
        self._entries[item.approval_id] = entry
        self._by_key[item.key] = item.approval_id
        self._by_nonce[(item.session_id, item.nonce)] = item.approval_id
        if running_loop() is not None:
            self._ensure_watcher(entry)
        return item

    def open(self, card: object, *, now_ms: int | None = None) -> ApprovalPending:
        return self.register(card, now_ms=now_ms)

    def track(self, card: object, *, now_ms: int | None = None) -> ApprovalPending:
        return self.register(card, now_ms=now_ms)

    def add(self, card: object, *, now_ms: int | None = None) -> ApprovalPending:
        return self.register(card, now_ms=now_ms)

    @override
    def _entry_for(self, approval_id: str) -> _Entry | None:
        entry = self._entries.get(approval_id)
        if entry is not None or self._source is None:
            return entry
        loader = getattr(self._source, "load", None)
        if not callable(loader):
            return None
        loaded = loader(approval_id)
        if loaded is None:
            return None
        _ = self.register(loaded)
        return self._entries.get(approval_id)

    @override
    def _principal_for(self, approval_id: str) -> _ContextPrincipal:
        entry = self._entry_for(approval_id)
        if entry is not None:
            card = entry.pending
            return _ContextPrincipal(
                card.project_id,
                card.session_id,
                card.tab_id,
                card.input_sha256,
                card.event_id,
            )
        result = self._results.get(approval_id)
        if result is not None:
            return _ContextPrincipal(
                result.project_id,
                result.session_id,
                result.tab_id,
                result.input_sha256,
                result.event_id,
            )
        return _ContextPrincipal()

    @override
    def _ensure_watcher(self, entry: _Entry) -> None:
        if entry.timer is not None:
            return
        loop = running_loop()
        if loop is None:
            return
        remaining = entry.pending.deadline_epoch_ms - clock_now_ms(self._clock)
        entry.timer = loop.call_later(
            max(0.0, remaining / 1000),
            self._timer_fired,
            entry.pending.approval_id,
        )

    def _timer_fired(self, approval_id: str) -> None:
        entry = self._entries.get(approval_id)
        if entry is None:
            return
        entry.timer = None
        self._spawn(self._timeout_entry(entry, now_ms=None, reason="deadline"))

    @override
    def _spawn(self, operation: Coroutine[object, object, ApprovalResult]) -> None:

        async def run() -> ApprovalResult:
            try:
                return await operation
            except BaseException:
                return failed_result("deadline")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task[ApprovalResult]) -> None:
        self._tasks.discard(task)
        if not task.cancelled():
            _ = task.exception()

    @override
    def _drop(self, entry: _Entry) -> None:
        card = entry.pending
        _ = self._entries.pop(card.approval_id, None)
        _ = self._by_key.pop(card.key, None)
        _ = self._by_nonce.pop((card.session_id, card.nonce), None)


def _same_identity(stored: ApprovalPending, offered: ApprovalPending) -> bool:
    return (
        stored.nonce == offered.nonce
        and stored.project_id == offered.project_id
        and stored.session_id == offered.session_id
        and stored.tab_id == offered.tab_id
        and stored.input_sha256 == offered.input_sha256
    )


def _context_conflict() -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.SECURITY,
        message="approval context differs from the pending card",
        details={"check": "context"},
    )


__all__ = ["_RegistryMixin"]
