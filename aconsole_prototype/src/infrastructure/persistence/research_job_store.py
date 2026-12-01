"""SQLite writer for the K04 idempotent research job.

The writer callback runs inside ``SqliteWriterThread``'s ``BEGIN IMMEDIATE`` /
``COMMIT`` pair. It first reads ``operation_replays`` by request id; an equal
digest reuses the stored job pointer, while a different digest is refused with
the same ``request_digest`` check as H23. A new request inserts the replay row
and the queued ``async_jobs`` row in that one transaction, so a crash or a
constraint failure cannot leave a digest without its job or a job without its
replay pointer.
"""

from __future__ import annotations

import sqlite3
import time
from typing import NoReturn, final

from application.use_cases.submit_research_dto import JobRef
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.id_generator import IdGenerator
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind
from infrastructure.persistence.job_repository import poll_job
from infrastructure.persistence.queued_job_insert import insert_queued_job
from infrastructure.persistence.replay_store import (
    ReplayRecord,
    insert_replay,
    load_replay,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_OPERATION = "research.submit"
_KIND = JobKind.PERPLEXITY_DEEP
_STAGE_LABEL = "queued"


@final
class SqliteResearchJobUnitOfWork:
    """A project-scoped research writer over one published producer."""

    def __init__(self, project_id: str, writer: SqliteWriterThread) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer

    @property
    def project_id(self) -> str:
        return self._project_id

    async def create_once(
        self,
        project_id: str,
        request_id: str,
        digest: str,
    ) -> JobRef:
        """Replay the stored job for ``digest`` or insert one queued row."""
        if project_id != self._project_id:
            _unauthorized(project_id, self._project_id)
        safe_request_id = _required_text(request_id, "request_id")
        safe_digest = _required_text(digest, "digest")
        return await self._writer.submit(
            lambda connection: self._create_once(
                connection,
                safe_request_id,
                safe_digest,
            ),
        )

    def _create_once(
        self,
        connection: sqlite3.Connection,
        request_id: str,
        digest: str,
    ) -> JobRef:
        scope = _scope_key(self._project_id)
        record = load_replay(connection, _OPERATION, scope, request_id)
        if record is not None:
            if record.request_digest != digest:
                _request_conflict(request_id)
            job = poll_job(connection, self._project_id, _job_id(record))
            if job is None:
                _bad_outcome()
            return _job_ref(job, created=False, digest=record.request_digest)
        job_id = IdGenerator.job_id()
        now = _now_ms()
        insert_replay(
            connection,
            _OPERATION,
            scope,
            request_id,
            digest,
            _encode_outcome(job_id),
            now,
        )
        job = insert_queued_job(
            connection,
            self._project_id,
            job_id,
            _KIND,
            request_id,
            now,
            stage_label=_STAGE_LABEL,
        )
        return _job_ref(job, created=True, digest=digest)


def _scope_key(project_id: str) -> str:
    payload: list[JsonValue] = [project_id]
    return JsonSerializer.dumps(payload)


def _encode_outcome(job_id: str) -> str:
    payload: dict[str, JsonValue] = {"job_id": job_id}
    return JsonSerializer.dumps(payload)


def _job_id(record: ReplayRecord) -> str:
    try:
        raw = JsonTextParser(record.outcome_json).parse()
    except AconsoleError:
        _bad_outcome()
    if not isinstance(raw, dict):
        _bad_outcome()
    job_id = raw.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        _bad_outcome()
    return job_id


def _job_ref(job: Job, *, created: bool, digest: str) -> JobRef:
    return JobRef(
        job_id=job.job_id,
        project_id=job.project_id,
        request_id=job.ref_id or "",
        digest=digest,
        status=job.status.value,
        created=created,
    )


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        _invalid(f"{field} must be a non-empty string", check=field)
    return value


def _request_conflict(request_id: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"request '{request_id}' was already used with a different digest",
        hint="Reuse the original research request for this request id",
        details={"check": "request_digest", "request_id": request_id},
    )


def _unauthorized(requested: str, scoped: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=f"unit of work for project {scoped} cannot write {requested}",
        details={"check": "project", "project_id": requested},
    )


def _bad_outcome() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="research replay outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "replay_outcome"},
    )


def _invalid(message: str, *, check: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = ["SqliteResearchJobUnitOfWork"]
