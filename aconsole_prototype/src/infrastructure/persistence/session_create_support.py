"""Value mapping and typed refusals for H23 session creation.

The unit of work keeps the transaction boundary and the reservation flow.
This module holds the canonical outcome JSON, the session snapshot mapping,
and the refusals shared by the create path so the unit of work stays small.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import NoReturn

from contracts.snapshot_dto import SessionSnapshot
from contracts.web_session import WEB_PROFILE
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.work_session import WorkSession
from infrastructure.persistence.replay_store import ReplayRecord


@dataclass(frozen=True, slots=True)
class SessionCreateOutcome:
    """The stored state of one H23 reservation."""

    session_id: str
    published: bool
    worktree_path: str | None = None


def decode_outcome(record: ReplayRecord) -> SessionCreateOutcome:
    """Parse and validate one stored replay outcome."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        bad_outcome()
    session_id = raw.get("session_id")
    published = raw.get("published")
    worktree_path = raw.get("worktree_path")
    if not isinstance(session_id, str) or not session_id:
        bad_outcome()
    if not isinstance(published, bool):
        bad_outcome()
    if worktree_path is not None and not isinstance(worktree_path, str):
        bad_outcome()
    return SessionCreateOutcome(
        session_id=session_id,
        published=published,
        worktree_path=worktree_path,
    )


def encode_outcome(outcome: SessionCreateOutcome) -> str:
    """Render one outcome as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "session_id": outcome.session_id,
        "published": outcome.published,
        "worktree_path": outcome.worktree_path,
    }
    return JsonSerializer.dumps(payload)


def session_snapshot(session: WorkSession, profile: str = "") -> SessionSnapshot:
    """Map one stored aggregate to the public session snapshot."""
    return SessionSnapshot(
        session_id=session.session_id,
        project_id=session.project_id,
        title=session.title,
        status=session.status.value,
        writer_tab_id=session.writer_tab_id,
        web=profile == WEB_PROFILE,
    )


def request_conflict(request_id: str) -> NoReturn:
    """Reject a request id that was already used with another payload."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"request '{request_id}' was already used with a different payload",
        hint="Reuse the original title and profile for this request id",
        details={"check": "request_digest", "request_id": request_id},
    )


def session_deleted(request_id: str, session_id: str) -> NoReturn:
    """Refuse a repeat of a request whose session was created and then deleted."""
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="The session created by this request was deleted",
        hint="Send a new request id to create another session",
        details={"check": "session_deleted", "request_id": request_id, "session_id": session_id},
    )


def bad_outcome() -> NoReturn:
    """Reject a corrupt replay outcome instead of guessing its fields."""
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="session replay outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "replay_outcome"},
    )


def unauthorized(requested: str, scoped: str) -> NoReturn:
    """Reject a unit of work that was asked to write another project."""
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=f"unit of work for project {scoped} cannot create in {requested}",
        details={"check": "project", "project_id": requested},
    )


def now_ms() -> int:
    """Current UTC time in epoch milliseconds."""
    return time.time_ns() // 1_000_000


__all__ = [
    "SessionCreateOutcome",
    "bad_outcome",
    "decode_outcome",
    "encode_outcome",
    "now_ms",
    "request_conflict",
    "session_deleted",
    "session_snapshot",
    "unauthorized",
]
