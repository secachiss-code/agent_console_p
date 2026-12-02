"""I15: enqueue one gate blast per scoped key and replay its receipt.

The in-memory writer below models the contract of the real project writer: the
receipt lookup, active-job lookup, and job insert happen under one lock, and
``finalize`` updates the job and inserts the receipt in one callback.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import pytest

from application.interfaces.outbound.ci_profile_runner_protocol import VerifiedCiProfile
from application.use_cases.enqueue_gate_blast import (
    EnqueueGateBlast,
    GateBlastRequest,
    GateCacheKey,
    GateJobRef,
    GateReceipt,
    GateStatus,
    GateVerdict,
    GateVerificationResult,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_PROJECT = "prj_i15"
_OTHER_PROJECT = "prj_other"
_OID_A = "a" * 40
_OID_B = "b" * 40
_OID_C = "c" * 40
_LIMIT = 2.0


@dataclass(frozen=True, slots=True)
class _Stage:
    name: str
    stack: str
    argv: tuple[str, ...]
    sandbox: str


@dataclass(frozen=True, slots=True)
class _Profile:
    version: int
    fail_fast: bool
    stages: tuple[_Stage, ...]
    tool_versions: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    project_ids: frozenset[str] = frozenset({_PROJECT})


@dataclass(frozen=True, slots=True)
class _Result:
    requested_oid: str
    verified_oid: str | None
    verdict: GateVerdict
    exit_code: int
    log: str = ""


def _profile(
    *,
    tool_versions: Mapping[str, str] | None = None,
    test_argv: tuple[str, ...] = ("pytest", "-q"),
) -> _Profile:
    return _Profile(
        version=1,
        fail_fast=False,
        stages=(
            _Stage("lint", "python", ("ruff", "check", "src"), "bwrap_ro"),
            _Stage("tests", "python", test_argv, "bwrap_ro"),
        ),
        tool_versions={"pytest": "8.3.0", "python": "3.15.0"}
        if tool_versions is None
        else tool_versions,
    )


class _Verifier:
    def __init__(
        self,
        result: _Result | None = None,
        *,
        gate: asyncio.Event | None = None,
        started: asyncio.Event | None = None,
    ) -> None:
        self.calls: int = 0
        self.oids: list[str] = []
        self.deadlines: list[float] = []
        self.profiles: list[VerifiedCiProfile] = []
        self._result: _Result = result or _Result(_OID_A, _OID_A, "passed", 0, "ok")
        self._gate: asyncio.Event | None = gate
        self._started: asyncio.Event = started or asyncio.Event()

    async def verify(
        self,
        profile: VerifiedCiProfile,
        *,
        checkout_oid: str,
        deadline: float,
    ) -> _Result:
        self.calls += 1
        self.profiles.append(profile)
        self.oids.append(checkout_oid)
        self.deadlines.append(deadline)
        _ = self._started.set()
        if self._gate is not None:
            _ = await self._gate.wait()
        return _Result(
            requested_oid=self._result.requested_oid or checkout_oid,
            verified_oid=self._result.verified_oid,
            verdict=self._result.verdict,
            exit_code=self._result.exit_code,
            log=self._result.log,
        )


@dataclass(slots=True)
class _JobRecord:
    job_id: str
    request: GateBlastRequest
    status: GateStatus = "running"
    receipt: GateReceipt | None = None
    verified_oid: str | None = None
    exit_code: int | None = None

    def ref(self, *, created: bool = False) -> GateJobRef:
        return GateJobRef(
            job_id=self.job_id,
            project_id=self.request.project_id,
            target_oid=self.request.target_oid,
            key=self.request.key,
            status=self.status,
            created=created,
            receipt=self.receipt,
            verified_oid=self.verified_oid,
            exit_code=self.exit_code,
        )


class _Store:
    """One project's writer, with atomic reserve/finalize callbacks."""

    def __init__(self, project_id: str = _PROJECT) -> None:
        self._project_id: str = project_id
        self._lock: asyncio.Lock = asyncio.Lock()
        self.jobs: dict[str, _JobRecord] = {}
        self.receipts: dict[GateCacheKey, GateReceipt] = {}
        self.active: dict[GateCacheKey, str] = {}
        self.reserve_calls: int = 0
        self.finalize_calls: int = 0
        self.commit_log: list[str] = []

    @property
    def project_id(self) -> str:
        return self._project_id

    async def reserve(self, request: GateBlastRequest) -> GateJobRef:
        self.reserve_calls += 1
        async with self._lock:
            receipt = self.receipts.get(request.key)
            if receipt is not None:
                record = self.jobs[receipt.job_id]
                return GateJobRef(
                    job_id=record.job_id,
                    project_id=record.request.project_id,
                    target_oid=request.target_oid,
                    key=request.key,
                    status="passed",
                    created=False,
                    receipt=receipt,
                    verified_oid=receipt.verified_oid,
                    exit_code=receipt.exit_code,
                )
            active = self.active.get(request.key)
            if active is not None:
                return self.jobs[active].ref(created=False)
            job_id = f"job_{len(self.jobs) + 1}"
            record = _JobRecord(job_id=job_id, request=request)
            self.jobs[job_id] = record
            self.active[request.key] = job_id
            return record.ref(created=True)

    async def finalize(
        self,
        job_id: str,
        result: GateVerificationResult,
        *,
        receipt: GateReceipt | None,
    ) -> GateJobRef:
        self.finalize_calls += 1
        async with self._lock:
            record = self.jobs[job_id]
            status = _final_status(result, receipt)
            # The job update and the receipt insert are one commit.
            record.status = status
            record.receipt = receipt
            record.verified_oid = result.verified_oid
            record.exit_code = result.exit_code
            if receipt is not None:
                self.receipts[record.request.key] = receipt
            _ = self.active.pop(record.request.key, None)
            self.commit_log.append("job+receipt" if receipt is not None else "job")
            return record.ref(created=False)

    def find(self, job_id: str) -> GateJobRef:
        """The I22-style scoped read used to prove the poll-visible status."""
        return self.jobs[job_id].ref(created=False)


def _final_status(
    result: GateVerificationResult,
    receipt: GateReceipt | None,
) -> GateStatus:
    if receipt is not None:
        return "passed"
    if result.verdict == "timeout":
        return "timeout"
    return "failed"


def _state_hash(_oid: str) -> str:
    return "state-v1"


def _use_case(
    store: _Store,
    verifier: _Verifier,
    *,
    state_hash: Callable[[str], str] = _state_hash,
    timeout: float = 5.0,
) -> EnqueueGateBlast:
    return EnqueueGateBlast(
        store,
        verifier,
        state_hash=state_hash,
        timeout=timeout,
    )


def test_same_key_queues_one_running_job_then_replays_the_receipt() -> None:
    asyncio.run(_same_key())


def test_changed_tool_version_gets_a_new_job_and_keeps_stale_receipts_out() -> None:
    asyncio.run(_changed_tool_version())


def test_passed_result_for_another_oid_never_makes_a_green_receipt() -> None:
    asyncio.run(_mismatched_oid())


def test_timeout_finishes_without_a_receipt_and_is_visible_through_poll() -> None:
    asyncio.run(_timeout())


def test_state_equal_commit_reuses_the_receipt_but_keeps_verified_provenance() -> None:
    asyncio.run(_state_equal_commit())


def test_branch_name_and_foreign_project_fail_before_reservation() -> None:
    asyncio.run(_invalid_inputs())


async def _same_key() -> None:
    gate = asyncio.Event()
    started = asyncio.Event()
    verifier = _Verifier(
        _Result(_OID_A, _OID_A, "passed", 0, "green"),
        gate=gate,
        started=started,
    )
    store = _Store()
    use_case = _use_case(store, verifier)
    profile = _profile()

    first = await use_case.enqueue(_Principal(), _OID_A, profile)
    assert first.created is True
    assert first.status == "running"
    assert first.receipt is None
    assert first.state_hash == "state-v1"
    _ = await asyncio.wait_for(started.wait(), _LIMIT)

    second = await use_case.enqueue(_Principal(), _OID_A, profile)
    assert second.created is False
    assert second.job_id == first.job_id
    assert second.status == "running"
    assert second.receipt is None
    assert verifier.calls == 1
    assert store.reserve_calls == 2
    assert len(store.jobs) == 1

    gate.set()
    finished = await asyncio.wait_for(use_case.wait(first.job_id), _LIMIT)
    assert finished is not None
    assert finished.status == "passed"
    assert finished.receipt is not None
    assert finished.receipt.verified_oid == _OID_A
    assert finished.receipt.requested_oid == _OID_A
    assert finished.receipt.state_hash == first.state_hash
    assert finished.receipt.profile_digest == first.profile_digest
    assert finished.receipt.tool_versions == first.tool_versions
    assert store.finalize_calls == 1
    assert store.commit_log == ["job+receipt"]

    cached = await use_case.enqueue(_Principal(), _OID_A, profile)
    assert cached.created is False
    assert cached.job_id == first.job_id
    assert cached.status == "passed"
    assert cached.receipt == finished.receipt
    assert verifier.calls == 1
    assert store.reserve_calls == 3
    assert store.finalize_calls == 1
    assert len(store.jobs) == 1
    assert len(store.receipts) == 1


async def _changed_tool_version() -> None:
    verifier = _Verifier()
    store = _Store()
    use_case = _use_case(store, verifier)
    profile_v1 = _profile(tool_versions={"pytest": "8.3.0"})
    profile_v2 = _profile(tool_versions={"pytest": "9.0.0"})

    first = await use_case.enqueue(_Principal(), _OID_A, profile_v1)
    first_done = await asyncio.wait_for(use_case.wait(first.job_id), _LIMIT)
    assert first_done is not None and first_done.receipt is not None

    second = await use_case.enqueue(_Principal(), _OID_A, profile_v2)
    assert second.created is True
    assert second.job_id != first.job_id
    assert second.state_hash == first.state_hash
    assert second.profile_digest == first.profile_digest
    assert second.tool_versions == (("pytest", "9.0.0"),)
    assert second.tool_versions != first.tool_versions
    second_done = await asyncio.wait_for(use_case.wait(second.job_id), _LIMIT)
    assert second_done is not None and second_done.receipt is not None

    # The old receipt is only reachable through the old tool version.
    old = await use_case.enqueue(_Principal(), _OID_A, profile_v1)
    assert old.job_id == first.job_id
    assert old.receipt == first_done.receipt
    new = await use_case.enqueue(_Principal(), _OID_A, profile_v2)
    assert new.job_id == second.job_id
    assert new.receipt == second_done.receipt
    assert new.receipt != old.receipt
    assert verifier.calls == 2
    assert len(store.jobs) == 2
    assert len(store.receipts) == 2


async def _mismatched_oid() -> None:
    verifier = _Verifier(_Result(_OID_A, _OID_C, "passed", 0, "wrong commit"))
    store = _Store()
    use_case = _use_case(store, verifier)

    ref = await use_case.enqueue(_Principal(), _OID_A, _profile())
    done = await asyncio.wait_for(use_case.wait(ref.job_id), _LIMIT)

    assert done is not None
    assert done.status == "failed"
    assert done.receipt is None
    assert done.verified_oid == _OID_C
    assert done.exit_code == 0
    assert store.receipts == {}
    assert store.find(ref.job_id).status == "failed"
    assert store.commit_log == ["job"]

    # With no green receipt and no active job, the same key starts a new job.
    retry = await use_case.enqueue(_Principal(), _OID_A, _profile())
    assert retry.created is True
    assert retry.job_id != ref.job_id
    _ = await asyncio.wait_for(use_case.wait(retry.job_id), _LIMIT)
    assert verifier.calls == 2


async def _timeout() -> None:
    verifier = _Verifier(_Result(_OID_A, _OID_A, "timeout", 124, "deadline exceeded"))
    store = _Store()
    use_case = _use_case(store, verifier)

    ref = await use_case.enqueue(_Principal(), _OID_A, _profile())
    done = await asyncio.wait_for(use_case.wait(ref.job_id), _LIMIT)

    assert done is not None
    assert done.status == "timeout"
    assert done.receipt is None
    assert store.receipts == {}
    assert store.find(ref.job_id).status == "timeout"
    assert store.find(ref.job_id).receipt is None
    assert verifier.deadlines and verifier.deadlines[0] > 0


async def _state_equal_commit() -> None:
    verifier = _Verifier()
    store = _Store()

    def same_tree(_oid: str) -> str:
        return "tree-without-report"

    use_case = _use_case(store, verifier, state_hash=same_tree)
    profile = _profile()

    first = await use_case.enqueue(_Principal(), _OID_A, profile)
    first_done = await asyncio.wait_for(use_case.wait(first.job_id), _LIMIT)
    assert first_done is not None and first_done.receipt is not None

    second = await use_case.enqueue(_Principal(), _OID_B, profile)
    assert second.created is False
    assert second.job_id == first.job_id
    assert second.target_oid == _OID_B
    assert second.receipt == first_done.receipt
    assert second.receipt is not None
    assert second.receipt.verified_oid == _OID_A
    assert second.receipt.state_hash == first.state_hash
    assert verifier.calls == 1
    assert verifier.oids == [_OID_A]


async def _invalid_inputs() -> None:
    verifier = _Verifier()
    store = _Store()
    use_case = _use_case(store, verifier)
    profile = _profile()

    with pytest.raises(AconsoleError) as foreign:
        _ = await use_case.enqueue(_Principal(project_id=_OTHER_PROJECT), _OID_A, profile)
    assert foreign.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert foreign.value.category == ErrorCategory.SECURITY
    assert store.reserve_calls == 0

    for branch in ("main", "HEAD", "refs/heads/main"):
        with pytest.raises(AconsoleError) as caught:
            _ = await use_case.enqueue(_Principal(), branch, profile)
        assert caught.value.code == ErrorCode.INVALID_PARAMS
        assert caught.value.category == ErrorCategory.VALIDATION
        assert caught.value.details["field"] == "target_oid"

    assert store.reserve_calls == 0
    assert verifier.calls == 0


def test_profile_digest_is_order_and_mapping_stable() -> None:
    from application.use_cases.enqueue_gate_blast import (
        canonical_tool_versions,
        profile_digest,
    )

    left = _profile(tool_versions={"pytest": "8.3.0", "python": "3.15.0"})
    right = _profile(tool_versions={"python": "3.15.0", "pytest": "8.3.0"})

    assert profile_digest(left) == profile_digest(right)
    assert canonical_tool_versions({"python": "3.15.0", "pytest": "8.3.0"}) == (
        ("pytest", "8.3.0"),
        ("python", "3.15.0"),
    )
    assert profile_digest(_profile(test_argv=("pytest", "-x"))) != profile_digest(left)
    assert inspect.iscoroutinefunction(EnqueueGateBlast.enqueue)
