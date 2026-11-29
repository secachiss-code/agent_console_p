"""Structured terminal outcome stored beside one async job.

State revision 0004 keeps ``async_jobs.status`` inside
``queued/running/succeeded/failed/cancelled``. A provider that needs a user
action is stored as ``failed`` with an ``action_required`` outcome in
``result_json``; the status column therefore never needs a wider CHECK.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.enums.domain_enums import JobOutcomeKind, JobStatus


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """The structured result stored beside a terminal job status."""

    kind: JobOutcomeKind
    reason_code: str | None = None
    message: str | None = None

    @classmethod
    def complete(cls) -> JobOutcome:
        return cls(JobOutcomeKind.COMPLETE)

    @classmethod
    def action_required(cls, reason_code: str, message: str | None = None) -> JobOutcome:
        return cls(JobOutcomeKind.ACTION_REQUIRED, reason_code, message)

    @classmethod
    def retryable_failure(cls, reason_code: str, message: str | None = None) -> JobOutcome:
        return cls(JobOutcomeKind.RETRYABLE_FAILURE, reason_code, message)

    @property
    def is_action_required(self) -> bool:
        return self.kind is JobOutcomeKind.ACTION_REQUIRED

    @property
    def terminal_status(self) -> JobStatus:
        if self.kind is JobOutcomeKind.COMPLETE:
            return JobStatus.SUCCEEDED
        return JobStatus.FAILED

    def to_json(self) -> str:
        payload: dict[str, JsonValue] = {"kind": self.kind.value}
        if self.reason_code is not None:
            payload["reason_code"] = self.reason_code
        if self.message is not None:
            payload["message"] = self.message
        return JsonSerializer.dumps(payload)

    @classmethod
    def from_json(cls, text: str) -> JobOutcome | None:
        try:
            raw = JsonTextParser(text).parse()
        except AconsoleError:
            return None
        if not isinstance(raw, dict):
            return None
        kind_value = raw.get("kind")
        if not isinstance(kind_value, str):
            return None
        try:
            kind = JobOutcomeKind(kind_value)
        except ValueError:
            return None
        return cls(
            kind=kind,
            reason_code=_optional_text(raw.get("reason_code")),
            message=_optional_text(raw.get("message")),
        )


def _optional_text(value: JsonValue) -> str | None:
    return value if isinstance(value, str) else None


__all__ = ["JobOutcome"]
