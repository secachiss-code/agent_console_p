"""T07: finish one pending approval exactly once.

The test uses the real state revision and the D21 repository as the terminal
CAS. A fake wall clock makes the 540 s boundary deterministic. Two HTTP
waiters share one future; cancelling one leaves the other alive. Allow and
Release race through the same pending row, a late decision receives the
already stored outcome, and the deadline commits the native fallback once.
Foreign tab, session, nonce, and action digest are refused before the row is
read or changed.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections import Counter
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.resolve_approval import (
    ApprovalPending,
    ApprovalResult,
    ResolveApproval,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus
from infrastructure.persistence.approval_repository import ApprovalRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_t07"
_SESSION = "ses_t07"
_TAB = "tab_t07"
_OTHER_TAB = "tab_t07_other"
_APPROVAL = "apr_t07"
_NONCE = "nonce-t07"
_DIGEST = "d" * 64
_BASE_MS = 1_700_000_000_000
_HOLD_MS = 540_000
_LIMIT = 10.0

_ENSURE_SESSION = " ".join(
    (
        "INSERT OR IGNORE INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_APPROVAL = " ".join(
    (
        "INSERT INTO approvals (",
        "approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
        "input_sha256, status, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_APPROVAL = " ".join(
    (
        "SELECT status, resolved_by, resolved_at_epoch_ms",
        "FROM approvals WHERE approval_id = ?",
    )
)


@dataclass(slots=True)
class _Clock:
    now: int

    def now_ms(self) -> int:
        return self.now


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    session_id: str = _SESSION
    tab_id: str = _TAB
    digest: str = _DIGEST


@dataclass(frozen=True, slots=True)
class _Stored:
    status: str
    resolved_by: str | None
    resolved_at_epoch_ms: int | None


class _Publisher:
    def __init__(self) -> None:
        self.results: list[ApprovalResult] = []

    async def approval_resolved(self, result: ApprovalResult) -> None:
        self.results.append(result)


class _D21Writer:
    """The production D21 repository behind the T07 writer port."""

    def __init__(self, repository: ApprovalRepository, writer: SqliteWriterThread) -> None:
        self._repository: ApprovalRepository = repository
        self._writer: SqliteWriterThread = writer

    async def decide(
        self,
        session_id: str,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        now_ms: int,
    ) -> object:
        return await self._repository.decide_async(
            self._writer,
            session_id,
            approval_id,
            nonce,
            decision,
            now_ms,
        )


@dataclass(slots=True)
class _Harness:
    path: Path
    writer: SqliteWriterThread
    clock: _Clock
    publisher: _Publisher
    service: ResolveApproval

    @property
    def principal(self) -> _Principal:
        return _Principal()

    def card(self, approval_id: str, *, created_at_epoch_ms: int = _BASE_MS) -> ApprovalPending:
        return ApprovalPending(
            approval_id=approval_id,
            nonce=_nonce(approval_id),
            project_id=_PROJECT,
            session_id=_SESSION,
            tab_id=_TAB,
            event_id=f"evt-{approval_id}",
            input_sha256=_DIGEST,
            created_at_epoch_ms=created_at_epoch_ms,
            hold_ms=_HOLD_MS,
        )

    def register(self, approval_id: str, *, created_at_epoch_ms: int = _BASE_MS) -> ApprovalPending:
        card = self.card(approval_id, created_at_epoch_ms=created_at_epoch_ms)
        _seed(self.path, card)
        return self.service.register(card)

    async def close(self) -> None:
        await self.writer.aclose()


def test_cancelled_waiter_leaves_the_shared_future_and_one_terminal_outcome(
    tmp_path: Path,
) -> None:
    asyncio.run(_cancelled_waiter(tmp_path))


async def _cancelled_waiter(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    try:
        card = harness.register(_APPROVAL)
        principal = harness.principal
        first = asyncio.create_task(
            harness.service.wait(principal, card.approval_id, card.nonce),
        )
        second = asyncio.create_task(
            harness.service.wait(principal, card.approval_id, card.nonce),
        )
        await _settle_loop()
        _ = first.cancel()
        _ = await asyncio.gather(first, return_exceptions=True)
        assert not second.done()
        assert _row(harness.path, _APPROVAL) == _Stored("pending", None, None)

        harness.clock.now = _BASE_MS + 1_000
        result = await asyncio.wait_for(
            harness.service.resolve(
                principal,
                card.approval_id,
                card.nonce,
                ApprovalDecision.ALLOW,
            ),
            _LIMIT,
        )
        waiter_result = await asyncio.wait_for(second, _LIMIT)

        assert result.applied
        assert result.status is ApprovalStatus.APPROVED
        assert result.decision is ApprovalDecision.ALLOW
        assert result.native_fallback is False
        assert waiter_result.status is ApprovalStatus.APPROVED
        assert waiter_result.decision is ApprovalDecision.ALLOW
        assert _row(harness.path, _APPROVAL) == _Stored(
            "approved",
            "user",
            harness.clock.now,
        )
        assert len(harness.publisher.results) == 1
        assert harness.service.pending_count == 0
        assert harness.service.watcher_count == 0

        harness.clock.now += 1
        late = await harness.service.resolve(
            principal,
            card.approval_id,
            card.nonce,
            ApprovalDecision.DENY,
        )
        assert late.existing
        assert not late.applied
        assert late.status is ApprovalStatus.APPROVED
        assert late.decision is ApprovalDecision.ALLOW
        assert len(harness.publisher.results) == 1
        assert _row(harness.path, _APPROVAL) == _Stored(
            "approved",
            "user",
            _BASE_MS + 1_000,
        )
    finally:
        await harness.close()


def test_competing_allow_and_release_write_exactly_one_terminal_row(
    tmp_path: Path,
) -> None:
    asyncio.run(_competing_decisions(tmp_path))


async def _competing_decisions(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    try:
        card = harness.register("apr_t07_race")
        harness.clock.now = _BASE_MS + _HOLD_MS - 1
        results = await asyncio.gather(
            harness.service.resolve(
                harness.principal,
                card.approval_id,
                card.nonce,
                ApprovalDecision.ALLOW,
            ),
            harness.service.release(
                harness.principal,
                card.approval_id,
                card.nonce,
            ),
        )
        counts = Counter("applied" if result.applied else "existing" for result in results)
        assert counts == Counter({"applied": 1, "existing": 1})
        stored = _row(harness.path, card.approval_id)
        assert stored.status in {"approved", "released_to_native"}
        assert stored.resolved_by == "user"
        assert stored.resolved_at_epoch_ms == harness.clock.now
        assert {result.status.value for result in results} == {stored.status}
        assert len(harness.publisher.results) == 1
        assert harness.service.watcher_count == 0
    finally:
        await harness.close()


def test_deadline_returns_native_fallback_and_a_late_decision_loses(
    tmp_path: Path,
) -> None:
    asyncio.run(_deadline_and_late(tmp_path))


async def _deadline_and_late(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    try:
        before = harness.register("apr_t07_before")
        boundary = harness.register("apr_t07_boundary")

        harness.clock.now = _BASE_MS + _HOLD_MS - 1
        allowed = await harness.service.resolve(
            harness.principal,
            before.approval_id,
            before.nonce,
            ApprovalDecision.ALLOW,
        )
        assert allowed.applied
        assert allowed.status is ApprovalStatus.APPROVED

        harness.clock.now = _BASE_MS + _HOLD_MS
        expired = await harness.service.resolve(
            harness.principal,
            boundary.approval_id,
            boundary.nonce,
            ApprovalDecision.RELEASE_TO_NATIVE,
        )
        assert expired.applied
        assert expired.status is ApprovalStatus.EXPIRED
        assert expired.decision is ApprovalDecision.TIMEOUT
        assert expired.native_fallback is True
        assert _row(harness.path, boundary.approval_id) == _Stored(
            "expired",
            "timeout",
            _BASE_MS + _HOLD_MS,
        )
        published = len(harness.publisher.results)

        harness.clock.now += 1
        late = await harness.service.resolve(
            harness.principal,
            boundary.approval_id,
            boundary.nonce,
            ApprovalDecision.ALLOW,
        )
        assert late.existing
        assert not late.applied
        assert late.status is ApprovalStatus.EXPIRED
        assert late.decision is ApprovalDecision.TIMEOUT
        assert late.native_fallback is True
        assert len(harness.publisher.results) == published
        assert _row(harness.path, boundary.approval_id) == _Stored(
            "expired",
            "timeout",
            _BASE_MS + _HOLD_MS,
        )
    finally:
        await harness.close()


def test_foreign_tab_nonce_and_digest_are_refused_before_the_row(
    tmp_path: Path,
) -> None:
    asyncio.run(_foreign_context(tmp_path))


async def _foreign_context(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    try:
        card = harness.register(_APPROVAL)
        foreign_tab = _Principal(tab_id=_OTHER_TAB)
        foreign_session = _Principal(session_id="ses_t07_other")
        foreign_digest = _Principal(digest="e" * 64)

        await _expect_error(
            harness.service.resolve(
                foreign_tab,
                card.approval_id,
                card.nonce,
                ApprovalDecision.ALLOW,
            ),
            ErrorCode.INGEST_TAB_MISMATCH,
            "tab",
        )
        await _expect_error(
            harness.service.resolve(
                foreign_session,
                card.approval_id,
                card.nonce,
                ApprovalDecision.ALLOW,
            ),
            ErrorCode.APPROVAL_NOT_FOUND,
            "session",
        )
        await _expect_error(
            harness.service.resolve(
                foreign_digest,
                card.approval_id,
                card.nonce,
                ApprovalDecision.ALLOW,
            ),
            ErrorCode.CONFIRM_TOKEN_INVALID,
            "digest",
        )
        await _expect_error(
            harness.service.resolve(
                harness.principal,
                card.approval_id,
                "stale-nonce",
                ApprovalDecision.ALLOW,
            ),
            ErrorCode.CONFIRM_TOKEN_INVALID,
            "nonce",
        )
        assert _row(harness.path, card.approval_id) == _Stored("pending", None, None)
        assert harness.publisher.results == []

        harness.clock.now = _BASE_MS + 10
        applied = await harness.service.resolve(
            harness.principal,
            card.approval_id,
            card.nonce,
            ApprovalDecision.DENY,
        )
        assert applied.applied
        assert applied.status is ApprovalStatus.REJECTED
        assert _row(harness.path, card.approval_id) == _Stored(
            "rejected",
            "user",
            harness.clock.now,
        )

        with pytest.raises(AconsoleError) as late_foreign:
            _ = await harness.service.resolve(
                foreign_tab,
                card.approval_id,
                card.nonce,
                ApprovalDecision.ALLOW,
            )
        assert late_foreign.value.code is ErrorCode.INGEST_TAB_MISMATCH
        assert len(harness.publisher.results) == 1
    finally:
        await harness.close()


async def _settle_loop() -> None:
    for _ in range(3):
        await asyncio.sleep(0)


async def _expect_error(
    operation: Coroutine[object, object, ApprovalResult],
    code: ErrorCode,
    check: str,
) -> None:
    try:
        _ = await operation
    except AconsoleError as raised:
        assert raised.code is code
        assert raised.details["check"] == check
    else:
        pytest.fail(f"expected {code.name}")


async def _harness(tmp_path: Path) -> _Harness:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    repository = ApprovalRepository()
    clock = _Clock(_BASE_MS)
    publisher = _Publisher()
    service = ResolveApproval(
        _D21Writer(repository, writer),
        clock=clock,
        publisher=publisher,
        pending=None,
    )
    return _Harness(path, writer, clock, publisher, service)


def _seed(path: Path, card: ApprovalPending) -> None:
    connection = open_project_writer(path)
    try:
        _ = connection.execute(
            _ENSURE_SESSION,
            (
                card.session_id,
                card.project_id,
                "T07 approval session",
                f"/worktrees/{card.session_id}",
                "active",
                None,
                0,
                0,
                None,
                None,
                card.created_at_epoch_ms,
                card.created_at_epoch_ms,
            ),
        ).close()
        _ = connection.execute(
            _INSERT_APPROVAL,
            (
                card.approval_id,
                card.session_id,
                card.nonce,
                card.tab_id,
                "shell",
                "rm -rf build",
                card.input_sha256,
                "pending",
                card.created_at_epoch_ms,
            ),
        ).close()
    finally:
        connection.close()


def _nonce(approval_id: str) -> str:
    return f"nonce-{approval_id}"


def _row(path: Path, approval_id: str) -> _Stored:
    connection = open_project_writer(path)
    try:
        cursor = connection.execute(_SELECT_APPROVAL, (approval_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw) or len(raw) != 3:
        raise AssertionError("expected one approvals row")
    status, resolved_by, resolved_at = raw[0], raw[1], raw[2]
    if not isinstance(status, str):
        raise AssertionError("status must be text")
    if resolved_by is not None and not isinstance(resolved_by, str):
        raise AssertionError("resolved_by must be text or NULL")
    if resolved_at is not None and (
        not isinstance(resolved_at, int) or isinstance(resolved_at, bool)
    ):
        raise AssertionError("resolved_at must be an integer or NULL")
    return _Stored(status, resolved_by, resolved_at)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
