"""Runtime fields shared by the T07 registry, wait, and commit mixins."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine

from application.use_cases.resolve_approval_dto import (
    APPROVAL_HOLD_MS,
    ApprovalPending,
    ApprovalResult,
)
from application.use_cases.resolve_approval_protocol import (
    Clock,
    PendingSource,
    TerminalPublisher,
)
from application.use_cases.resolve_approval_types import _ContextPrincipal, _Entry
from application.use_cases.resolve_approval_writer import bind_repository
from domain.enums.domain_enums import ApprovalDecision


class _RuntimeBase:
    """The pending index and the shared dependencies of one resolver."""

    _writer: object | None
    _clock: object | None
    _publisher: object | None
    _audit: object | None
    _source: object | None
    _hold_ms: int
    _entries: dict[str, _Entry]
    _results: dict[str, ApprovalResult]
    _by_key: dict[tuple[str, str, str], str]
    _by_nonce: dict[tuple[str, str], str]
    _tasks: set[asyncio.Task[ApprovalResult]]

    def __init__(
        self,
        writer: object | None = None,
        broker: object | None = None,
        *,
        clock: Clock | object | None = None,
        publisher: TerminalPublisher | object | None = None,
        publish: object | None = None,
        audit: object | None = None,
        repository: object | None = None,
        sql_writer: object | None = None,
        pending: PendingSource | object | None = None,
        hold_ms: int = APPROVAL_HOLD_MS,
        **extra: object,
    ) -> None:
        if writer is None:
            writer = _object(extra.get("decisions")) or _object(extra.get("decision_writer"))
        selected = writer if writer is not None else broker
        if repository is None:
            repository = _object(extra.get("repo"))
        if sql_writer is None:
            sql_writer = _object(extra.get("writer_thread")) or _object(extra.get("connection"))
        if selected is not None and callable(getattr(repository, "decide_async", None)):
            if sql_writer is not None or not callable(getattr(selected, "decide", None)):
                selected = bind_repository(repository, sql_writer or selected)
        elif repository is not None and sql_writer is not None:
            selected = bind_repository(repository, sql_writer)
        if pending is None:
            pending = _object(extra.get("store")) or _object(extra.get("pending_source"))
        if clock is None:
            clock = _object(extra.get("now_clock"))
        self._writer = selected
        self._clock = clock
        self._publisher = publisher if publisher is not None else publish
        self._audit = audit
        self._source = pending
        self._hold_ms = hold_ms
        self._entries = {}
        self._results = {}
        self._by_key = {}
        self._by_nonce = {}
        self._tasks = set()

    @property
    def pending_cards(self) -> tuple[ApprovalPending, ...]:
        return tuple(entry.pending for entry in self._entries.values())

    async def resolve(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
        choice: ApprovalDecision,
    ) -> ApprovalResult:
        del principal, approval_id, nonce, choice
        raise NotImplementedError

    def _entry_for(self, approval_id: str) -> _Entry | None:
        del approval_id
        raise NotImplementedError

    def _principal_for(self, approval_id: str) -> _ContextPrincipal:
        del approval_id
        raise NotImplementedError

    def _ensure_watcher(self, entry: _Entry) -> None:
        del entry
        raise NotImplementedError

    def _spawn(self, operation: Coroutine[object, object, ApprovalResult]) -> None:
        del operation
        raise NotImplementedError

    def _drop(self, entry: _Entry) -> None:
        del entry
        raise NotImplementedError

    async def _timeout_entry(
        self,
        entry: _Entry,
        *,
        now_ms: int | None,
        reason: str,
    ) -> ApprovalResult:
        del entry, now_ms, reason
        raise NotImplementedError

    async def _resolve_ephemeral(
        self,
        principal: object,
        approval_id: str,
        nonce: str,
        choice: ApprovalDecision,
    ) -> ApprovalResult:
        del principal, approval_id, nonce, choice
        raise NotImplementedError

    async def _write(
        self,
        pending: ApprovalPending,
        choice: ApprovalDecision,
        now_ms: int,
    ) -> ApprovalResult:
        del pending, choice, now_ms
        raise NotImplementedError

    async def _settle(self, entry: _Entry, result: ApprovalResult) -> None:
        del entry, result
        raise NotImplementedError

    async def _publish(self, result: ApprovalResult) -> None:
        del result
        raise NotImplementedError


def _object(value: object) -> object | None:
    return value if value is not None else None


__all__ = ["_RuntimeBase"]
