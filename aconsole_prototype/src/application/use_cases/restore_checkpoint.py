"""Apply one confirmed rollback to a previously previewed checkpoint.

The preview is loaded inside the principal project/session scope. The
checkpoint and working tree are prepared by S10 while the owner's writer
lock is held, then the one-shot confirmation is consumed. A durable
``started`` record receives the safety-snapshot ref before the first write.
Only after the verified apply does the record become terminal.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type Status = Literal["succeeded", "failed", "outcome_unknown"]
type Failure = Literal["backup_failed", "backup_audit_failed", "apply_failed", "audit_failed"]


@dataclass(frozen=True, slots=True)
class _Actor:
    project_id: str
    session_id: str
    tab_id: str


@dataclass(frozen=True, slots=True)
class _Stamp:
    head_oid: str | None
    index_digest: str
    worktree_digest: str


@dataclass(frozen=True, slots=True)
class _Preview:
    preview_id: str
    project_id: str
    session_id: str
    checkpoint_id: str
    checkpoint_ref: str
    checkpoint_oid: str
    expected: _Stamp
    expires_at_ms: int


@dataclass(frozen=True, slots=True)
class _PreparedRestore:
    plan_digest: str
    expected: _Stamp


@dataclass(frozen=True, slots=True)
class _RestoreResult:
    operation_id: str
    status: Status
    backup_ref: str | None
    reason: Failure | None = None


Actor = _Actor
Stamp = _Stamp
Preview = _Preview
PreparedRestore = _PreparedRestore
RestoreResult = _RestoreResult


class _LockedWorktree(Protocol):
    async def prepare(self, preview: Preview) -> PreparedRestore: ...
    async def backup(self, expected: Stamp) -> str: ...
    async def apply_verified(self, plan: PreparedRestore) -> None: ...


class _Worktrees(Protocol):
    def lock_writer(self, actor: Actor) -> AbstractAsyncContextManager[_LockedWorktree]: ...


class _Repository(Protocol):
    async def get_for(self, actor: Actor, preview_id: str) -> Preview: ...
    async def begin(self, actor: Actor, preview: Preview, digest: str) -> str: ...
    async def attach_backup(self, operation_id: str, backup_ref: str) -> None: ...
    async def finish(self, operation_id: str, *, failure: Failure | None) -> None: ...


class _Clock(Protocol):
    def epoch_ms(self) -> int: ...


def action_digest(preview: Preview) -> str:
    """Bind the token to the exact preview, checkpoint, scope, and stamp."""
    payload = (
        "checkpoint.restore.v1", preview.preview_id, preview.project_id,
        preview.session_id, preview.checkpoint_id, preview.checkpoint_ref,
        preview.checkpoint_oid, preview.expected.head_oid,
        preview.expected.index_digest, preview.expected.worktree_digest,
        preview.expires_at_ms,
    )
    canonical = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


class RestoreCheckpoint:
    def __init__(
        self, repository: _Repository, worktrees: _Worktrees,
        confirm: ConsumeConfirmToken, clock: _Clock,
    ) -> None:
        self._repository: _Repository = repository
        self._worktrees: _Worktrees = worktrees
        self._confirm: ConsumeConfirmToken = confirm
        self._clock: _Clock = clock

    async def execute(self, actor: Actor, preview_id: str, token_id: str) -> RestoreResult:
        preview = await self._repository.get_for(actor, preview_id)
        if (preview.project_id, preview.session_id) != (actor.project_id, actor.session_id):
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message="Restore preview is outside the session scope",
            )

        refusal: AconsoleError | None = None
        async with self._worktrees.lock_writer(actor) as workspace:
            try:
                return await self._execute_locked(workspace, actor, preview, token_id)
            except AconsoleError as error:
                refusal = error
        if refusal is None:
            raise RuntimeError("Restore execution ended without a result")
        raise refusal

    async def _execute_locked(
        self, workspace: _LockedWorktree, actor: Actor, preview: Preview, token_id: str,
    ) -> RestoreResult:
        if self._clock.epoch_ms() >= preview.expires_at_ms:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.VALIDATION,
                message="Restore preview expired",
            )
        plan = await workspace.prepare(preview)
        if plan.expected != preview.expected:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.VALIDATION,
                message="Worktree changed after restore preview",
            )
        digest = action_digest(preview)
        _ = await asyncio.to_thread(self._confirm.execute, actor, token_id, digest)
        operation_id = await self._repository.begin(actor, preview, digest)
        return await self._apply(operation_id, workspace, plan)

    async def _apply(
        self, operation_id: str, workspace: _LockedWorktree, plan: PreparedRestore,
    ) -> RestoreResult:
        backup_ref: str | None = None
        stage: Failure = "backup_failed"
        failure: Failure | None = None
        try:
            backup_ref = await workspace.backup(plan.expected)
            stage = "backup_audit_failed"
            await self._repository.attach_backup(operation_id, backup_ref)
            stage = "apply_failed"
            await workspace.apply_verified(plan)
        except asyncio.CancelledError:
            await self._finish_after_cancel(operation_id, backup_ref, stage)
            raise
        except Exception:
            failure = stage
        return await self._finish(operation_id, backup_ref, failure=failure)

    async def _finish_after_cancel(
        self, operation_id: str, backup_ref: str | None, failure: Failure,
    ) -> None:
        """Leave a terminal audit even when the owner cancels the running task."""
        del backup_ref
        try:
            await asyncio.shield(self._repository.finish(operation_id, failure=failure))
        except Exception:
            return

    async def _finish(
        self, operation_id: str, backup_ref: str | None, *, failure: Failure | None,
    ) -> RestoreResult:
        try:
            await self._repository.finish(operation_id, failure=failure)
        except Exception:
            return RestoreResult(operation_id, "outcome_unknown", backup_ref, "audit_failed")
        status: Status = "succeeded" if failure is None else "failed"
        return RestoreResult(operation_id, status, backup_ref, failure)
