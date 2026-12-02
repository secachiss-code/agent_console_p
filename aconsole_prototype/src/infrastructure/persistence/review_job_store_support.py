"""Payloads, replay decoding, and fixed refusals for the K10 job store."""

from __future__ import annotations

import time
from typing import NoReturn

from application.use_cases.submit_research_dto import JobRef
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.entities.job import Job
from infrastructure.persistence.replay_store import ReplayRecord
from infrastructure.research.api_research_provider_dto import ProviderOutcome

OPERATION = "research.review.submit"


def result_payload(outcome: ProviderOutcome) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {
        "kind": outcome.kind.value,
        "attempts": outcome.attempts,
    }
    if outcome.reason_code is not None:
        payload["reason_code"] = outcome.reason_code
    if outcome.message is not None:
        payload["message"] = outcome.message
    if outcome.answer is not None:
        payload["answer"] = {
            "body": outcome.answer.body,
            "provider_id": outcome.answer.provider_id,
            "request_id": outcome.answer.request_id,
            "sources": [
                {"url": source.url, "title": source.title} for source in outcome.answer.sources
            ],
        }
    return payload


def scope_key(project_id: str) -> str:
    payload: list[JsonValue] = [project_id]
    return JsonSerializer.dumps(payload)


def encode_outcome(job_id: str) -> str:
    payload: dict[str, JsonValue] = {"job_id": job_id}
    return JsonSerializer.dumps(payload)


def job_id_from(record: ReplayRecord) -> str:
    try:
        raw = JsonTextParser(record.outcome_json).parse()
    except AconsoleError:
        bad_outcome()
    if not isinstance(raw, dict):
        bad_outcome()
    job_id = raw.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        bad_outcome()
    return job_id


def job_ref(job: Job, *, created: bool, digest: str) -> JobRef:
    return JobRef(
        job_id=job.job_id,
        project_id=job.project_id,
        request_id=job.ref_id or "",
        digest=digest,
        status=job.status.value,
        created=created,
    )


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def require_scoped(requested: str, scoped: str) -> None:
    if requested != scoped:
        unauthorized(requested, scoped)


def required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        invalid(f"{field} must be a non-empty string", check=field)
    return value


def request_conflict(request_id: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"request '{request_id}' was already used with a different review diff",
        hint="Reuse the original redacted diff for this request id",
        details={"check": "request_digest", "request_id": request_id},
    )


def unauthorized(requested: str, scoped: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=f"review store for project {scoped} cannot write {requested}",
        details={"check": "project", "project_id": requested},
    )


def bad_outcome() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="review replay outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "replay_outcome"},
    )


def invalid(message: str, *, check: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = [
    "OPERATION",
    "bad_outcome",
    "encode_outcome",
    "job_id_from",
    "job_ref",
    "now_ms",
    "request_conflict",
    "required_text",
    "require_scoped",
    "result_payload",
    "scope_key",
    "unauthorized",
]
