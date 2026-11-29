"""D21: one pending approval accepts exactly one terminal decision.

The test uses the real state revision 0003 approvals table. Two connections
race Allow against Deny; only one UPDATE may change the pending row and the
loser receives the stored decision. A repeat call returns that same decision.
A stale nonce, another session, or an unknown id is refused without touching
the row. The 540 s deadline is checked at 1 ms before the boundary and at the
boundary itself, and a terminal Timeout can commit its expiry.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision, ApprovalStatus
from infrastructure.persistence.approval_repository import (
    APPROVAL_HOLD_MS,
    DecisionOutcome,
    DecisionResult,
    decide,
)
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer

_PROJECT = "prj_d21"
_SESSION = "ses_d21"
_OTHER_SESSION = "ses_d21_other"
_APPROVAL = "apr_d21"
_TAB = "tab_d21"
_NOW_MS = 1_700_000_000_000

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


@dataclass(frozen=True, slots=True)
class _Stored:
    status: str
    resolved_by: str | None
    resolved_at_epoch_ms: int | None


def test_allow_deny_race_writes_exactly_one_terminal_row(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    _seed(path, _APPROVAL, created_at_epoch_ms=_NOW_MS - 1_000)
    barrier = threading.Barrier(2)
    decisions = (ApprovalDecision.ALLOW, ApprovalDecision.DENY)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_race_decide, path, decision, barrier) for decision in decisions]
        results = [future.result(timeout=20) for future in futures]

    counts = Counter(result.outcome for result in results)
    assert counts == Counter({DecisionOutcome.APPLIED: 1, DecisionOutcome.EXISTING: 1})
    applied = next(result for result in results if result.applied)
    existing = next(result for result in results if result.existing)
    stored = _row(path, _APPROVAL)

    assert stored.status in {"approved", "rejected"}
    assert stored.resolved_by == "user"
    assert stored.resolved_at_epoch_ms == _NOW_MS
    assert applied.status.value == stored.status
    assert existing.status.value == stored.status
    assert applied.decision is existing.decision
    assert applied.terminal and existing.terminal
    assert existing.resolved_at_epoch_ms == _NOW_MS


def test_repeat_returns_the_stored_decision_without_a_second_write(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    _seed(path, _APPROVAL, created_at_epoch_ms=_NOW_MS - 1_000)
    connection = open_project_writer(path)
    try:
        first = decide(
            connection,
            _SESSION,
            _APPROVAL,
            _nonce(_APPROVAL),
            ApprovalDecision.ALLOW,
            _NOW_MS,
        )
        assert first.applied
        assert first.status is ApprovalStatus.APPROVED
        assert first.decision is ApprovalDecision.ALLOW
        assert first.resolved_at_epoch_ms == _NOW_MS

        confirmed = decide(
            connection,
            _SESSION,
            _APPROVAL,
            _nonce(_APPROVAL),
            ApprovalDecision.DENY,
            _NOW_MS + 5,
        )
        assert confirmed.existing
        assert not confirmed.applied
        assert confirmed.status is ApprovalStatus.APPROVED
        assert confirmed.decision is ApprovalDecision.ALLOW
        assert confirmed.resolved_at_epoch_ms == _NOW_MS
    finally:
        connection.close()

    stored = _row(path, _APPROVAL)
    assert stored.status == "approved"
    assert stored.resolved_at_epoch_ms == _NOW_MS


def test_context_mismatch_never_changes_the_row(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    _seed(path, _APPROVAL, created_at_epoch_ms=_NOW_MS - 1_000)
    connection = open_project_writer(path)
    try:
        _expect_error(
            connection,
            _SESSION,
            _APPROVAL,
            "stale-nonce",
            ApprovalDecision.ALLOW,
            ErrorCode.CONFIRM_TOKEN_INVALID,
        )
        _expect_error(
            connection,
            _OTHER_SESSION,
            _APPROVAL,
            _nonce(_APPROVAL),
            ApprovalDecision.DENY,
            ErrorCode.APPROVAL_NOT_FOUND,
        )
        _expect_error(
            connection,
            _SESSION,
            "apr_d21_unknown",
            "any-nonce",
            ApprovalDecision.ALLOW,
            ErrorCode.APPROVAL_NOT_FOUND,
        )
        pending = _row(path, _APPROVAL)
        assert pending == _Stored("pending", None, None)

        saved = decide(
            connection,
            _SESSION,
            _APPROVAL,
            _nonce(_APPROVAL),
            ApprovalDecision.ALLOW,
            _NOW_MS,
        )
        assert saved.applied
        _expect_error(
            connection,
            _SESSION,
            _APPROVAL,
            "stale-nonce",
            ApprovalDecision.DENY,
            ErrorCode.CONFIRM_TOKEN_INVALID,
        )
    finally:
        connection.close()

    stored = _row(path, _APPROVAL)
    assert stored == _Stored("approved", "user", _NOW_MS)


def test_deadline_boundary_and_timeout_keep_one_terminal_row(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    before = "apr_d21_before"
    at_boundary = "apr_d21_boundary"
    timed = "apr_d21_timeout"
    _seed(path, before, created_at_epoch_ms=_NOW_MS - APPROVAL_HOLD_MS + 1)
    _seed(path, at_boundary, created_at_epoch_ms=_NOW_MS - APPROVAL_HOLD_MS)
    _seed(path, timed, created_at_epoch_ms=_NOW_MS - APPROVAL_HOLD_MS)
    connection = open_project_writer(path)
    try:
        allowed = decide(
            connection,
            _SESSION,
            before,
            _nonce(before),
            ApprovalDecision.ALLOW,
            _NOW_MS,
        )
        assert allowed.applied
        assert allowed.status is ApprovalStatus.APPROVED

        late = decide(
            connection,
            _SESSION,
            at_boundary,
            _nonce(at_boundary),
            ApprovalDecision.DENY,
            _NOW_MS,
        )
        assert late.expired
        assert not late.applied
        assert late.status is ApprovalStatus.PENDING
        assert late.resolved_at_epoch_ms is None
        assert _row(path, at_boundary) == _Stored("pending", None, None)

        timeout = decide(
            connection,
            _SESSION,
            timed,
            _nonce(timed),
            ApprovalDecision.TIMEOUT,
            _NOW_MS,
        )
        assert timeout.applied
        assert timeout.status is ApprovalStatus.EXPIRED
        assert timeout.decision is ApprovalDecision.TIMEOUT
        assert timeout.resolved_at_epoch_ms == _NOW_MS

        after = decide(
            connection,
            _SESSION,
            timed,
            _nonce(timed),
            ApprovalDecision.ALLOW,
            _NOW_MS + 1,
        )
        assert after.existing
        assert not after.applied
        assert after.status is ApprovalStatus.EXPIRED
        assert after.decision is ApprovalDecision.TIMEOUT
        assert after.resolved_at_epoch_ms == _NOW_MS
    finally:
        connection.close()

    assert _row(path, timed) == _Stored("expired", "timeout", _NOW_MS)


def test_decide_reuses_the_callers_transaction(tmp_path: Path) -> None:
    path = _open_state(tmp_path)
    _seed(path, _APPROVAL, created_at_epoch_ms=_NOW_MS - 1_000)
    connection = open_project_writer(path)
    try:
        _ = connection.execute("BEGIN IMMEDIATE").close()
        try:
            result = decide(
                connection,
                _SESSION,
                _APPROVAL,
                _nonce(_APPROVAL),
                ApprovalDecision.ALLOW,
                _NOW_MS,
            )
            assert result.applied
            assert _row_on(connection, _APPROVAL).status == "approved"
        finally:
            _ = connection.execute("ROLLBACK").close()
    finally:
        connection.close()

    assert _row(path, _APPROVAL) == _Stored("pending", None, None)


def _race_decide(
    path: Path,
    decision: ApprovalDecision,
    barrier: threading.Barrier,
) -> DecisionResult:
    connection = open_project_writer(path)
    try:
        _ = barrier.wait(timeout=10)
        return decide(connection, _SESSION, _APPROVAL, _nonce(_APPROVAL), decision, _NOW_MS)
    finally:
        connection.close()


def _expect_error(
    connection: sqlite3.Connection,
    session_id: str,
    approval_id: str,
    nonce: str,
    decision: ApprovalDecision,
    code: ErrorCode,
) -> None:
    with pytest.raises(AconsoleError) as raised:
        _ = decide(connection, session_id, approval_id, nonce, decision, _NOW_MS)
    assert raised.value.code is code


def _open_state(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _seed(path: Path, approval_id: str, *, created_at_epoch_ms: int) -> None:
    connection = open_project_writer(path)
    try:
        _ = connection.execute(
            _ENSURE_SESSION,
            (
                _SESSION,
                _PROJECT,
                "D21 approval session",
                f"/worktrees/{_SESSION}",
                "active",
                None,
                0,
                0,
                None,
                None,
                created_at_epoch_ms,
                created_at_epoch_ms,
            ),
        ).close()
        _ = connection.execute(
            _INSERT_APPROVAL,
            (
                approval_id,
                _SESSION,
                _nonce(approval_id),
                _TAB,
                "shell",
                "rm -rf build",
                "a" * 64,
                "pending",
                created_at_epoch_ms,
            ),
        ).close()
    finally:
        connection.close()


def _nonce(approval_id: str) -> str:
    return f"nonce-{approval_id}"


def _row(path: Path, approval_id: str) -> _Stored:
    connection = open_project_writer(path)
    try:
        return _row_on(connection, approval_id)
    finally:
        connection.close()


def _row_on(connection: sqlite3.Connection, approval_id: str) -> _Stored:
    cursor = connection.execute(_SELECT_APPROVAL, (approval_id,))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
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
