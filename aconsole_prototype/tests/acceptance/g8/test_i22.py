"""I22: return the scoped status and receipt of one gate job.

The in-memory readers below model the contract of the project-scoped gate
reader: a lookup is bound to one project and returns only a gate job. The test
also feeds raw D22 rows, so the use case is checked against the persisted job
shape as well as the I15 job pointer. A foreign id and a research job produce
the same not-found refusal, and a passed status without stored evidence is
never reported as success.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from application.use_cases.enqueue_gate_blast import (
    GateCacheKey,
    GateJobRef,
    GateReceipt,
    GateStatus,
)
from application.use_cases.poll_gate_job import GateJobSource, GateJobView, PollGateJob
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.job import Job
from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobKind, JobStatus

_PROJECT = "prj_i22"
_OTHER_PROJECT = "prj_i22_other"
_TARGET_OID = "a" * 40
_VERIFIED_OID = "b" * 40
_STALE_OID = "c" * 40
_RECEIPT_ID = "rcp_i22_passed"
_SECRET_TOKEN = "sk-fixture-i22-secret-1234567890"
_NOW_MS = 1_700_000_000_000


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    project_ids: frozenset[str] = frozenset({_PROJECT})


def _key(state_hash: str = "state-i22") -> GateCacheKey:
    return GateCacheKey(
        state_hash=state_hash,
        profile_digest="profile-i22",
        tool_versions=(("pytest", "8.3.0"),),
    )


def _receipt(
    job_id: str,
    *,
    project_id: str = _PROJECT,
    receipt_id: str = _RECEIPT_ID,
    verified_oid: str = _VERIFIED_OID,
    exit_code: int = 0,
) -> GateReceipt:
    return GateReceipt(
        receipt_id=receipt_id,
        job_id=job_id,
        project_id=project_id,
        key=_key(),
        requested_oid=_TARGET_OID,
        verified_oid=verified_oid,
        exit_code=exit_code,
        log="ok",
    )


def _ref(
    job_id: str,
    status: GateStatus,
    *,
    project_id: str = _PROJECT,
    receipt: GateReceipt | None = None,
    verified_oid: str | None = None,
    exit_code: int | None = None,
    target_oid: str = _TARGET_OID,
    state_hash: str = "state-i22",
) -> GateJobRef:
    return GateJobRef(
        job_id=job_id,
        project_id=project_id,
        target_oid=target_oid,
        key=_key(state_hash),
        status=status,
        created=False,
        receipt=receipt,
        verified_oid=verified_oid,
        exit_code=exit_code,
    )


def _job(
    job_id: str,
    kind: JobKind,
    status: JobStatus,
    *,
    project_id: str = _PROJECT,
    result: dict[str, JsonValue] | None = None,
    progress_pct: int = 0,
    stage_label: str = "queued",
) -> Job:
    return Job(
        job_id=job_id,
        kind=kind,
        ref_id="node_i22",
        status=status,
        progress_pct=progress_pct,
        stage_label=stage_label,
        result_json=None if result is None else JsonSerializer.dumps(result),
        error_json=None,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
        project_id=project_id,
    )


@dataclass(slots=True)
class _Store:
    project_id: str = _PROJECT
    calls: int = 0
    records: dict[str, GateJobSource] | None = None

    def __post_init__(self) -> None:
        self.records = {}

    def add(self, record: GateJobSource) -> None:
        assert self.records is not None
        self.records[record.job_id] = record

    def find_scoped(self, project_id: str, job_id: str) -> GateJobSource | None:
        self.calls += 1
        if project_id != self.project_id:
            return None
        assert self.records is not None
        return self.records.get(job_id)


class _LeakyStore:
    """A buggy reader that returns a foreign row instead of refusing it."""

    def __init__(self, foreign: GateJobRef) -> None:
        self._foreign: GateJobRef = foreign
        self.project_id: str = _PROJECT
        self.calls: int = 0

    def find_scoped(self, project_id: str, job_id: str) -> GateJobSource | None:
        self.calls += 1
        _ = (project_id, job_id)
        return self._foreign


@dataclass(frozen=True, slots=True)
class _ExplodingStore:
    project_id: str = _PROJECT

    def find_scoped(self, project_id: str, job_id: str) -> GateJobSource | None:
        raise RuntimeError(f"provider rejected {_SECRET_TOKEN} for {project_id}/{job_id}")


def test_running_returns_id_without_receipt_and_passed_keeps_stored_oid() -> None:
    asyncio.run(_running_and_passed())


def test_failed_and_timeout_keep_their_verdict_and_provenance() -> None:
    asyncio.run(_failed_and_timeout())


def test_passed_without_a_receipt_is_not_masked_as_success() -> None:
    asyncio.run(_missing_receipt())


def test_foreign_and_research_jobs_are_refused_without_leaking_data() -> None:
    asyncio.run(_foreign_and_research())


def test_d22_rows_are_scoped_and_require_a_stored_receipt() -> None:
    asyncio.run(_d22_rows())


def test_reader_failure_is_reported_as_infra_and_redacted() -> None:
    asyncio.run(_exploding_reader())


async def _running_and_passed() -> None:
    store = _Store()
    store.add(_ref("job_running", "running"))
    store.add(
        _ref(
            "job_passed",
            "passed",
            receipt=_receipt("job_passed"),
            verified_oid=_VERIFIED_OID,
            exit_code=0,
        )
    )
    use_case = PollGateJob(store)

    running = await use_case.poll(_Principal(), "job_running")
    assert running.job_id == "job_running"
    assert running.project_id == _PROJECT
    assert running.kind is JobKind.GATE_BLAST
    assert running.status == "running"
    assert running.running is True
    assert running.queued is False
    assert running.terminal is False
    assert running.receipt is None
    assert running.passed is False
    assert running.report_ref is None
    assert running.verified_oid is None
    assert running.exit_code is None
    assert running.target_oid == _TARGET_OID
    assert running.state_hash == "state-i22"
    assert running.profile_digest == "profile-i22"

    passed = await use_case.poll(_Principal(), "job_passed")
    assert passed.job_id == "job_passed"
    assert passed.status == "passed"
    assert passed.terminal is True
    assert passed.running is False
    assert passed.passed is True
    assert passed.receipt is not None
    assert passed.receipt.receipt_id == _RECEIPT_ID
    assert passed.report_ref == _RECEIPT_ID
    assert passed.receipt_id == _RECEIPT_ID
    # The provenance is the OID actually checked, not the requested target.
    assert passed.verified_oid == _VERIFIED_OID
    assert passed.verified_oid != passed.target_oid
    assert passed.receipt.verified_oid == _VERIFIED_OID
    assert passed.exit_code == 0
    assert store.calls == 2

    assert not hasattr(passed, "result_json")
    assert not hasattr(passed, "error_json")
    assert _SECRET_TOKEN not in repr(passed)


async def _failed_and_timeout() -> None:
    store = _Store()
    store.add(
        _ref(
            "job_failed",
            "failed",
            receipt=_receipt("job_failed"),
            verified_oid=_STALE_OID,
            exit_code=1,
        )
    )
    store.add(
        _ref(
            "job_timeout",
            "timeout",
            verified_oid=_STALE_OID,
            exit_code=124,
        )
    )
    use_case = PollGateJob(store)

    failed = await use_case.poll(_Principal(), "job_failed")
    assert failed.status == "failed"
    assert failed.terminal is True
    assert failed.passed is False
    assert failed.receipt is None
    assert failed.report_ref is None
    assert failed.verified_oid == _STALE_OID
    assert failed.exit_code == 1

    timed_out = await use_case.poll(_Principal(), "job_timeout")
    assert timed_out.status == "timeout"
    assert timed_out.terminal is True
    assert timed_out.passed is False
    assert timed_out.receipt is None
    assert timed_out.report_ref is None
    assert timed_out.verified_oid == _STALE_OID
    assert timed_out.exit_code == 124


async def _missing_receipt() -> None:
    store = _Store()
    store.add(
        _ref(
            "job_no_receipt",
            "passed",
            receipt=None,
            verified_oid=_VERIFIED_OID,
            exit_code=0,
        )
    )
    view = await PollGateJob(store).poll(_Principal(), "job_no_receipt")

    assert view.status == "failed"
    assert view.passed is False
    assert view.receipt is None
    assert view.report_ref is None
    assert view.verified_oid == _VERIFIED_OID
    assert view.exit_code == 0


async def _foreign_and_research() -> None:
    store = _Store()
    store.add(
        _ref(
            "job_owned",
            "passed",
            receipt=_receipt("job_owned"),
            verified_oid=_VERIFIED_OID,
        )
    )
    store.add(
        _job(
            "job_research",
            JobKind.PERPLEXITY_DEEP,
            JobStatus.RUNNING,
            progress_pct=50,
            stage_label="provider",
        )
    )
    use_case = PollGateJob(store)

    with pytest.raises(AconsoleError) as foreign:
        _ = await use_case.poll(_Principal(), "job_other_project")
    with pytest.raises(AconsoleError) as missing:
        _ = await use_case.poll(_Principal(), "job_missing")
    with pytest.raises(AconsoleError) as research:
        _ = await use_case.poll(_Principal(), "job_research")

    assert foreign.value.code == ErrorCode.INVALID_PARAMS
    assert foreign.value.category == ErrorCategory.VALIDATION
    assert foreign.value.details["check"] == "job"
    assert str(foreign.value) == str(missing.value)
    assert dict(foreign.value.details) == dict(missing.value.details)
    assert str(research.value) == str(foreign.value)
    assert dict(research.value.details) == dict(foreign.value.details)
    assert "job_research" not in str(research.value)

    other_reader = _Store(project_id=_OTHER_PROJECT)
    other_reader.add(_ref("job_owned", "passed", project_id=_OTHER_PROJECT))
    with pytest.raises(AconsoleError) as scoped:
        _ = await PollGateJob(other_reader).poll(_Principal(), "job_owned")
    assert scoped.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert scoped.value.category == ErrorCategory.SECURITY
    assert scoped.value.details["check"] == "project"
    assert other_reader.calls == 0

    leaky = _LeakyStore(_ref("job_foreign", "passed", project_id=_OTHER_PROJECT))
    with pytest.raises(AconsoleError) as leaked:
        _ = await PollGateJob(leaky).poll(_Principal(), "job_foreign")
    assert leaked.value.code == ErrorCode.INVALID_PARAMS
    assert leaked.value.details["check"] == "job"
    assert _OTHER_PROJECT not in str(leaked.value)
    assert leaky.calls == 1


async def _d22_rows() -> None:
    store = _Store()
    store.add(
        _job(
            "job_d22_queued",
            JobKind.GATE_BLAST,
            JobStatus.QUEUED,
        )
    )
    store.add(
        _job(
            "job_d22_passed",
            JobKind.GATE_BLAST,
            JobStatus.SUCCEEDED,
            progress_pct=100,
            stage_label="finished",
            result={
                "receipt": {
                    "receipt_id": _RECEIPT_ID,
                    "job_id": "job_d22_passed",
                    "project_id": _PROJECT,
                    "passed": True,
                    "verified_oid": _VERIFIED_OID,
                    "exit_code": 0,
                }
            },
        )
    )
    store.add(
        _job(
            "job_d22_failed",
            JobKind.GATE_BLAST,
            JobStatus.FAILED,
            progress_pct=100,
            stage_label="finished",
            result={"verified_oid": _STALE_OID, "exit_code": 1},
        )
    )
    store.add(
        _job(
            "job_d22_succeeded_without_receipt",
            JobKind.GATE_BLAST,
            JobStatus.SUCCEEDED,
            progress_pct=100,
            stage_label="finished",
            result={"kind": JobOutcome.complete().kind.value},
        )
    )
    store.add(
        _job(
            "job_d22_research",
            JobKind.PERPLEXITY_DEEP,
            JobStatus.SUCCEEDED,
            progress_pct=100,
            stage_label="finished",
            result={"kind": JobOutcome.complete().kind.value},
        )
    )
    use_case = PollGateJob(store)

    queued = await use_case.poll(_Principal(), "job_d22_queued")
    assert queued.status == "queued"
    assert queued.queued is True
    assert queued.receipt is None
    assert queued.verified_oid is None

    passed = await use_case.poll(_Principal(), "job_d22_passed")
    assert passed.status == "passed"
    assert passed.passed is True
    assert passed.report_ref == _RECEIPT_ID
    assert passed.verified_oid == _VERIFIED_OID
    assert passed.exit_code == 0
    assert passed.created_at_epoch_ms == _NOW_MS
    assert passed.updated_at_epoch_ms == _NOW_MS

    failed = await use_case.poll(_Principal(), "job_d22_failed")
    assert failed.status == "failed"
    assert failed.passed is False
    assert failed.receipt is None
    assert failed.verified_oid == _STALE_OID
    assert failed.exit_code == 1

    unreceipted = await use_case.poll(_Principal(), "job_d22_succeeded_without_receipt")
    assert unreceipted.status == "failed"
    assert unreceipted.passed is False
    assert unreceipted.receipt is None
    assert unreceipted.report_ref is None

    with pytest.raises(AconsoleError) as research:
        _ = await use_case.poll(_Principal(), "job_d22_research")
    assert research.value.code == ErrorCode.INVALID_PARAMS
    assert research.value.details["check"] == "job"


async def _exploding_reader() -> None:
    poll = PollGateJob(_ExplodingStore())
    with pytest.raises(AconsoleError) as failed:
        _ = await poll.poll(_Principal(), "job_i22_boom")
    assert failed.value.code == ErrorCode.POLICY_UNSUPPORTED
    assert failed.value.category == ErrorCategory.INFRA
    assert failed.value.details["check"] == "job_read"
    assert _SECRET_TOKEN not in str(failed.value)
    assert _SECRET_TOKEN not in repr(failed.value.details)
    assert "[REDACTED]" in repr(failed.value.details)
    assert failed.value.__cause__ is None


def test_invalid_job_id_is_refused_before_the_reader() -> None:
    store = _Store()
    use_case = PollGateJob(store)
    for invalid in ("", "bad\x00id"):
        with pytest.raises(AconsoleError) as caught:
            _ = asyncio.run(use_case.poll(_Principal(), invalid))
        assert caught.value.code == ErrorCode.INVALID_PARAMS
        assert caught.value.details["check"] == "job_id"
    assert store.calls == 0


def test_view_does_not_expose_raw_payloads() -> None:
    view = GateJobView(
        job_id="job_shape",
        project_id=_PROJECT,
        status="running",
    )
    assert view.id == "job_shape"
    assert view.kind is JobKind.GATE_BLAST
    assert not hasattr(view, "result_json")
    assert not hasattr(view, "error_json")
    assert not hasattr(view, "key")
