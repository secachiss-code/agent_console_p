"""Return the status and receipt of one project-scoped gate job.

I22 reads a gate job through a :class:`GateJobReader` that is already bound to
one project and one job kind. A missing id, an id owned by another project, and
an id of a research job produce the same not-found refusal, so the caller cannot
probe foreign rows or reuse a research job as a gate result.

A queued or running job returns its id and status without a successful receipt.
A terminal job returns the actual verdict and the provenance that was stored
with it. A ``passed`` status is only reported when the reader supplies a
matching successful receipt; a failed or timeout job never inherits a receipt,
and a passed job whose receipt is missing is reported as failed rather than
masking the missing evidence as success. The returned view never contains raw
``result_json`` or ``error_json`` payloads.

The port may return an I15 :class:`GateJobRef`, a D22 :class:`Job` row, or an
already projected :class:`GateJobView`. D22 rows are projected here from their
status and optional stored receipt document, so the concrete SQLite adapter can
stay in infrastructure.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable
from dataclasses import dataclass, replace
from typing import NoReturn, Protocol, final

from application.use_cases.enqueue_gate_blast import (
    GateCacheKey,
    GateJobRef,
    GateReceipt,
    GateStatus,
    Principal,
)
from application.use_cases.poll_research_job_safe import safe_text
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_text_parser import JsonTextParser, JsonValue
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus

type GateJobSource = GateJobView | GateJobRef | Job

_ACTIVE = frozenset({"queued", "running"})
_TERMINAL = frozenset({"passed", "failed", "timeout"})
_MAX_PARSE_CHARS = 65_536


class GateReceiptView(Protocol):
    """The receipt fields the poll may expose."""

    @property
    def receipt_id(self) -> str: ...

    @property
    def job_id(self) -> str: ...

    @property
    def project_id(self) -> str: ...

    @property
    def verified_oid(self) -> str: ...

    @property
    def exit_code(self) -> int: ...

    @property
    def passed(self) -> bool: ...


class GateJobReader(Protocol):
    """A project-scoped reader of one gate job by project and id.

    The implementation must read only ``project_id``'s state database and must
    return the row only when it is a gate job. Returning ``None`` for a foreign
    project and for an unknown id keeps the two refusals indistinguishable.
    """

    @property
    def project_id(self) -> str:
        """The project this reader may return rows for."""
        ...

    def find_scoped(
        self,
        project_id: str,
        job_id: str,
    ) -> GateJobSource | None | Awaitable[GateJobSource | None]:
        """Return the gate job only when it belongs to ``project_id``."""
        ...


@dataclass(frozen=True, slots=True)
class GateJobView:
    """The safe projection of one gate job for its owning project."""

    job_id: str
    project_id: str
    status: GateStatus
    kind: JobKind = JobKind.GATE_BLAST
    receipt: GateReceiptView | None = None
    verified_oid: str | None = None
    exit_code: int | None = None
    target_oid: str | None = None
    state_hash: str | None = None
    profile_digest: str | None = None
    tool_versions: tuple[tuple[str, str], ...] = ()
    created_at_epoch_ms: int = 0
    updated_at_epoch_ms: int = 0

    @property
    def id(self) -> str:
        """Alias used by callers that name the job pointer ``id``."""
        return self.job_id

    @property
    def running(self) -> bool:
        """Whether the job is queued or currently running."""
        return self.status in _ACTIVE

    @property
    def queued(self) -> bool:
        """Whether the job has not started yet."""
        return self.status == "queued"

    @property
    def terminal(self) -> bool:
        """Whether the job has reached a terminal gate verdict."""
        return self.status in _TERMINAL

    @property
    def passed(self) -> bool:
        """Whether a stored successful receipt proves this job passed."""
        return self.status == "passed" and self.receipt is not None and self.receipt.passed

    @property
    def report_ref(self) -> str | None:
        """The stored receipt id exposed as the validated report reference."""
        return None if self.receipt is None else self.receipt.receipt_id

    @property
    def receipt_id(self) -> str | None:
        """Alias for :attr:`report_ref`."""
        return self.report_ref


@final
class PollGateJob:
    """Read one gate job without crossing a project or kind boundary."""

    def __init__(self, jobs: GateJobReader) -> None:
        self._jobs: GateJobReader = jobs

    async def poll(self, principal: Principal, job_id: str) -> GateJobView:
        """Return ``job_id`` only when it is a gate job of the principal."""
        project_id = _authorize(principal, self._jobs)
        safe_job_id = _required_id(job_id)
        source = await _read(self._jobs, project_id, safe_job_id)
        if source is None:
            _not_found()
        view = _as_view(source, project_id)
        if (
            view.job_id != safe_job_id
            or view.kind != JobKind.GATE_BLAST
            or view.project_id not in ("", project_id)
        ):
            _not_found()
        return _sanitized(view, project_id)

    async def execute(self, principal: Principal, job_id: str) -> GateJobView:
        """Command-style alias for callers that use ``execute``."""
        return await self.poll(principal, job_id)


async def poll(
    principal: Principal,
    job_id: str,
    *,
    jobs: GateJobReader,
) -> GateJobView:
    """Module-level form of :meth:`PollGateJob.poll`."""
    return await PollGateJob(jobs).poll(principal, job_id)


async def _read(
    jobs: GateJobReader,
    project_id: str,
    job_id: str,
) -> GateJobSource | None:
    """Call a sync or async scoped reader and return only a typed source."""
    try:
        result: object = jobs.find_scoped(project_id, job_id)
        if inspect.isawaitable(result):
            result = await result
    except AconsoleError:
        raise
    except Exception as error:
        raise _read_failed(error) from None
    return _as_source(result)


def _as_source(value: object) -> GateJobSource | None:
    if value is None or isinstance(value, (GateJobView, GateJobRef, Job)):
        return value
    raise _read_failed(TypeError("gate job reader returned an unknown value"))


def _as_view(source: GateJobSource, project_id: str) -> GateJobView:
    if isinstance(source, GateJobView):
        return source
    if isinstance(source, GateJobRef):
        return _ref_view(source)
    return _job_view(source, project_id)


def _ref_view(ref: GateJobRef) -> GateJobView:
    key: GateCacheKey = ref.key
    return GateJobView(
        job_id=ref.job_id,
        project_id=ref.project_id,
        status=ref.status,
        kind=JobKind.GATE_BLAST,
        receipt=ref.receipt,
        verified_oid=ref.verified_oid,
        exit_code=ref.exit_code,
        target_oid=ref.target_oid,
        state_hash=key.state_hash,
        profile_digest=key.profile_digest,
        tool_versions=key.tool_versions,
    )


def _job_view(job: Job, project_id: str) -> GateJobView:
    payload = _payload(job.result_json)
    receipt = _stored_receipt(payload, job, project_id)
    status = _job_status(job, payload, receipt)
    return GateJobView(
        job_id=job.job_id,
        project_id=job.project_id or project_id,
        status=status,
        kind=job.kind,
        receipt=receipt,
        verified_oid=receipt.verified_oid
        if receipt is not None
        else _first_text(payload, ("verified_oid", "verified_commit_oid")),
        exit_code=receipt.exit_code
        if receipt is not None
        else _first_int(payload, ("exit_code", "exit")),
        target_oid=_first_text(payload, ("target_oid", "requested_oid", "checkout_oid")),
        created_at_epoch_ms=job.created_at_epoch_ms,
        updated_at_epoch_ms=job.updated_at_epoch_ms,
    )


def _job_status(
    job: Job,
    payload: dict[str, JsonValue],
    receipt: GateReceiptView | None,
) -> GateStatus:
    if job.status is JobStatus.QUEUED:
        return "queued"
    if job.status is JobStatus.RUNNING:
        return "running"
    if job.status is JobStatus.SUCCEEDED:
        return "passed" if receipt is not None else "failed"
    if _first_text(payload, ("verdict",)) == "timeout":
        return "timeout"
    return "failed"


def _stored_receipt(
    payload: dict[str, JsonValue],
    job: Job,
    project_id: str,
) -> GateReceiptView | None:
    """Rebuild the stored receipt document of a D22 result, if it is valid."""
    nested = payload.get("receipt")
    document = nested if isinstance(nested, dict) else payload
    receipt_id = _first_text(document, ("receipt_id", "report_ref", "id"))
    verified_oid = _first_text(document, ("verified_oid", "verified_commit_oid"))
    if receipt_id is None or verified_oid is None:
        return None
    stored_passed = document.get("passed") is True
    if not stored_passed and _first_text(document, ("verdict",)) != "passed":
        return None
    exit_code = _first_int(document, ("exit_code", "exit"))
    return _StoredReceipt(
        receipt_id=receipt_id,
        job_id=_first_text(document, ("job_id",)) or job.job_id,
        project_id=_first_text(document, ("project_id",)) or project_id,
        verified_oid=verified_oid,
        exit_code=0 if exit_code is None else exit_code,
    )


@dataclass(frozen=True, slots=True)
class _StoredReceipt:
    receipt_id: str
    job_id: str
    project_id: str
    verified_oid: str
    exit_code: int

    @property
    def passed(self) -> bool:
        return True


def _sanitized(view: GateJobView, project_id: str) -> GateJobView:
    """Apply the active/terminal receipt rules to one typed view."""
    if view.status in _ACTIVE:
        return replace(
            view,
            project_id=project_id,
            kind=JobKind.GATE_BLAST,
            receipt=None,
            verified_oid=None,
            exit_code=None,
        )
    if view.status not in _TERMINAL:
        _not_found()

    receipt = _valid_receipt(view.receipt, view.job_id, project_id)
    status: GateStatus = view.status
    verified_oid = _optional_text(view.verified_oid)
    exit_code = _optional_int(view.exit_code)
    if status == "passed":
        if receipt is None:
            # A passed status without matching stored evidence is a failure.
            status = "failed"
        else:
            verified_oid = receipt.verified_oid
            exit_code = receipt.exit_code
    else:
        receipt = None
    return replace(
        view,
        project_id=project_id,
        kind=JobKind.GATE_BLAST,
        status=status,
        receipt=receipt,
        verified_oid=verified_oid,
        exit_code=exit_code,
    )


def _valid_receipt(
    receipt: GateReceiptView | None,
    job_id: str,
    project_id: str,
) -> GateReceiptView | None:
    """Return only a successful receipt that belongs to this job/project."""
    if receipt is None or not receipt.passed:
        return None
    if not _text(receipt.receipt_id) or not _text(receipt.verified_oid):
        return None
    if receipt.job_id not in ("", job_id):
        return None
    if receipt.project_id not in ("", project_id):
        return None
    return receipt


def _payload(text: str | None) -> dict[str, JsonValue]:
    if not text or len(text) > _MAX_PARSE_CHARS:
        return {}
    try:
        raw: JsonValue = JsonTextParser(text).parse()
    except AconsoleError:
        return {}
    return raw if isinstance(raw, dict) else {}


def _first_text(payload: dict[str, JsonValue], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _first_int(payload: dict[str, JsonValue], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _authorize(principal: Principal, jobs: GateJobReader) -> str:
    raw: object = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("principal must name a confirmed project", check="project")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", None)
    if access is not None and project_id not in access:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot read gate jobs for project {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    scoped = getattr(jobs, "project_id", "")
    if isinstance(scoped, str) and scoped and scoped != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"gate job reader for project {scoped} cannot serve {project_id}",
            details={"check": "project", "project_id": project_id},
        )
    return project_id


def _required_id(job_id: object) -> str:
    if not isinstance(job_id, str) or not job_id or "\x00" in job_id:
        _invalid("job_id must be a non-empty string", check="job_id")
    return job_id


def _not_found() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="gate job is not available in this project",
        details={"check": "job"},
    )


def _read_failed(error: Exception) -> AconsoleError:
    reason = safe_text(str(error))
    details = {"check": "job_read", "reason": reason or "unreadable"}
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="gate job state could not be read",
        hint="Retry the poll or repair the async_jobs row",
        details=details,
    )


def _invalid(message: str, *, check: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = [
    "GateJobReader",
    "GateJobSource",
    "GateJobView",
    "GateReceipt",
    "GateReceiptView",
    "GateStatus",
    "Job",
    "PollGateJob",
    "Principal",
    "poll",
]
