"""Queue one Gate Blast for an exact commit or replay a matching receipt.

A Gate Blast is keyed by three values, never by a branch name:

``(state_hash, profile_digest, tool_versions)``

``state_hash`` is the I14 tree digest, in which the frozen plan's declared
artifacts have already been removed. ``profile_digest`` is a canonical digest of
the verified CI profile, and ``tool_versions`` is the sorted toolchain tuple.
A report-only commit can move ``HEAD`` while the state hash stays the same, so
the verified commit is stored separately as provenance on the receipt.

The writer port performs one atomic reservation: it looks for a successful
receipt first, then for a queued or running job with the same scoped key, and
only then inserts a running job. Two callers racing on one key therefore get
one job. A matching receipt is returned immediately and starts no verifier.

A newly created job starts verification after that commit. The verifier checks
the exact ``target_oid`` in its independent target and returns the OID it
actually checked. A successful receipt is written only when all of the
following hold:

* ``verdict == "passed"``
* ``exit_code == 0``
* ``requested_oid == target_oid``
* ``verified_oid == target_oid``

A passed verdict for another OID is therefore not a green receipt. A timeout
finishes the job as ``timeout`` with no receipt, so a later poll can report it.
The job update and the receipt insert happen in one ``finalize`` writer
callback.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import math
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, NoReturn, Protocol, cast, final

from application.interfaces.outbound.ci_profile_runner_protocol import VerifiedCiProfile
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

type GateVerdict = Literal["passed", "failed", "timeout"]
type GateStatus = Literal["queued", "running", "passed", "failed", "timeout"]
type StateHashSource = Callable[[str], str | Awaitable[str]]
type ToolVersionInput = Mapping[str, str] | Iterable[tuple[str, str]]
type ToolVersionSource = Callable[
    [VerifiedCiProfile], ToolVersionInput | Awaitable[ToolVersionInput]
]
type TaskSpawn = Callable[[Awaitable[None]], asyncio.Task[None]]

_PROFILE_SCHEMA = "aconsole.gate.profile/1"
_DEFAULT_TIMEOUT = 900.0
_TERMINAL = frozenset({"passed", "failed", "timeout"})
_VERDICTS = frozenset({"passed", "failed", "timeout"})
_HEX = frozenset("0123456789abcdef")
_MAX_LOG = 65536


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project allowed to own the gate job."""
        ...


class GateVerificationResult(Protocol):
    """The S05 result fields used by the receipt predicate."""

    @property
    def requested_oid(self) -> str: ...

    @property
    def verified_oid(self) -> str | None: ...

    @property
    def verdict(self) -> GateVerdict: ...

    @property
    def exit_code(self) -> int: ...

    @property
    def log(self) -> str: ...


class GateVerifier(Protocol):
    """Verify one exact commit in the independent S05 environment."""

    async def verify(
        self,
        profile: VerifiedCiProfile,
        *,
        checkout_oid: str,
        deadline: float,
    ) -> GateVerificationResult:
        """Return the verdict and the OID actually checked."""
        ...


@dataclass(frozen=True, slots=True)
class GateCacheKey:
    """The project-scoped receipt and active-job key."""

    state_hash: str
    profile_digest: str
    tool_versions: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        _ = _required_text(self.state_hash, "state_hash")
        _ = _required_text(self.profile_digest, "profile_digest")
        canonical = canonical_tool_versions(self.tool_versions)
        if canonical != self.tool_versions:
            object.__setattr__(self, "tool_versions", canonical)

    @property
    def tools(self) -> Mapping[str, str]:
        """The key's tool versions as a read-only mapping view."""
        return dict(self.tool_versions)


@dataclass(frozen=True, slots=True)
class GateBlastRequest:
    """One project-scoped reservation request handed to the writer port."""

    project_id: str
    target_oid: str
    key: GateCacheKey


@dataclass(frozen=True, slots=True)
class GateReceipt:
    """A successful Gate Blast receipt with separate commit provenance."""

    receipt_id: str
    job_id: str
    project_id: str
    key: GateCacheKey
    requested_oid: str
    verified_oid: str
    exit_code: int
    log: str = ""

    @property
    def state_hash(self) -> str:
        """The I14 tree digest used by the scoped key."""
        return self.key.state_hash

    @property
    def profile_digest(self) -> str:
        """The canonical digest of the verified CI profile."""
        return self.key.profile_digest

    @property
    def tool_versions(self) -> tuple[tuple[str, str], ...]:
        """The sorted toolchain tuple used by the scoped key."""
        return self.key.tool_versions

    @property
    def passed(self) -> bool:
        """A stored receipt is always successful by construction."""
        return True


@dataclass(frozen=True, slots=True)
class GateJobRef:
    """The stable pointer returned for a gate job or a matching receipt."""

    job_id: str
    project_id: str
    target_oid: str
    key: GateCacheKey
    status: GateStatus
    created: bool = False
    receipt: GateReceipt | None = None
    verified_oid: str | None = None
    exit_code: int | None = None

    @property
    def id(self) -> str:
        """Alias used by callers that name the job pointer ``id``."""
        return self.job_id

    @property
    def state_hash(self) -> str:
        return self.key.state_hash

    @property
    def profile_digest(self) -> str:
        return self.key.profile_digest

    @property
    def tool_versions(self) -> tuple[tuple[str, str], ...]:
        return self.key.tool_versions

    @property
    def reused(self) -> bool:
        """True when this call returned an existing job or a receipt."""
        return not self.created

    @property
    def running(self) -> bool:
        return self.status in {"queued", "running"}

    @property
    def terminal(self) -> bool:
        return self.status in _TERMINAL

    @property
    def passed(self) -> bool:
        return self.status == "passed" and self.receipt is not None


class GateBlastUnitOfWork(Protocol):
    """A project-scoped writer for the gate receipt and job rows.

    ``reserve`` must read the receipt and active job, and insert a running job,
    inside one writer transaction. ``finalize`` must update the job and insert
    the optional successful receipt inside one writer callback.
    """

    @property
    def project_id(self) -> str:
        """The project this unit of work may write."""
        ...

    async def reserve(self, request: GateBlastRequest) -> GateJobRef:
        """Return a receipt, an active job, or a newly inserted running job."""
        ...

    async def finalize(
        self,
        job_id: str,
        result: GateVerificationResult,
        *,
        receipt: GateReceipt | None,
    ) -> GateJobRef:
        """Commit the terminal job state and the optional receipt together."""
        ...


@final
class EnqueueGateBlast:
    """Reserve one scoped gate job, then verify the exact commit off the loop."""

    def __init__(
        self,
        jobs: GateBlastUnitOfWork,
        verifier: GateVerifier,
        *,
        state_hash: StateHashSource,
        tool_versions: ToolVersionSource | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        spawn: TaskSpawn | None = None,
    ) -> None:
        self._jobs: GateBlastUnitOfWork = jobs
        self._verifier: GateVerifier = verifier
        self._state_hash: StateHashSource = state_hash
        self._tool_versions: ToolVersionSource = (
            _profile_tool_versions if tool_versions is None else tool_versions
        )
        self._timeout: float = _validated_timeout(timeout)
        self._spawn: TaskSpawn = _spawn_task if spawn is None else spawn
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._results: dict[str, GateJobRef] = {}

    async def enqueue(
        self,
        principal: Principal,
        target_oid: str,
        profile: VerifiedCiProfile,
    ) -> GateJobRef:
        """Return the one job for this key, or its matching successful receipt."""
        project_id = _authorize(principal, self._jobs.project_id)
        oid = _exact_oid(target_oid)
        state_hash = await _resolve_state_hash(self._state_hash, oid)
        tools = canonical_tool_versions(await _resolve_tool_versions(self._tool_versions, profile))
        key = GateCacheKey(
            state_hash=state_hash,
            profile_digest=profile_digest(profile),
            tool_versions=tools,
        )
        request = GateBlastRequest(project_id=project_id, target_oid=oid, key=key)
        ref = await self._jobs.reserve(request)
        if not ref.created or ref.terminal:
            return ref

        deadline = asyncio.get_running_loop().time() + self._timeout
        task = self._spawn(self._run(request, profile, ref.job_id, deadline))
        self._tasks[ref.job_id] = task
        task.add_done_callback(lambda finished: self._finished(ref.job_id, finished))
        return ref

    async def execute(
        self,
        principal: Principal,
        target_oid: str,
        profile: VerifiedCiProfile,
    ) -> GateJobRef:
        """Command-style alias for callers that use ``execute``."""
        return await self.enqueue(principal, target_oid, profile)

    async def wait(self, job_id: str) -> GateJobRef | None:
        """Wait for the verification task of ``job_id`` and return its result.

        The method is intended for tests and for callers that want to join a
        task they already own. A normal MCP caller polls I22 instead.
        """
        task = self._tasks.get(job_id)
        if task is not None:
            await task
            if self._tasks.get(job_id) is task:
                _ = self._tasks.pop(job_id, None)
        return self._results.get(job_id)

    async def _run(
        self,
        request: GateBlastRequest,
        profile: VerifiedCiProfile,
        job_id: str,
        deadline: float,
    ) -> None:
        try:
            result = await self._verifier.verify(
                profile,
                checkout_oid=request.target_oid,
                deadline=deadline,
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            result = _failed_result(request.target_oid, error)

        verified = _verified_result(result, request.target_oid)
        receipt = make_receipt(result, job_id=job_id, request=request) if verified else None
        final = await self._jobs.finalize(job_id, result, receipt=receipt)
        self._results[job_id] = final

    def _finished(self, job_id: str, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        if task.exception() is not None:
            return
        if self._tasks.get(job_id) is task:
            _ = self._tasks.pop(job_id, None)


async def enqueue(
    principal: Principal,
    target_oid: str,
    profile: VerifiedCiProfile,
    *,
    jobs: GateBlastUnitOfWork,
    verifier: GateVerifier,
    state_hash: StateHashSource,
    tool_versions: ToolVersionSource | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> GateJobRef:
    """Module-level form of :meth:`EnqueueGateBlast.enqueue`.

    Keep the ``EnqueueGateBlast`` instance when the caller also needs
    :meth:`EnqueueGateBlast.wait`; this form returns as soon as the job is
    reserved.
    """
    use_case = EnqueueGateBlast(
        jobs,
        verifier,
        state_hash=state_hash,
        tool_versions=tool_versions,
        timeout=timeout,
    )
    return await use_case.enqueue(principal, target_oid, profile)


def profile_digest(profile: VerifiedCiProfile) -> str:
    """Return the canonical SHA-256 digest of a verified CI profile."""
    version = _profile_int(profile, "version")
    fail_fast = _profile_bool(profile, "fail_fast")
    stages = _stage_documents(profile)
    payload: dict[str, JsonValue] = {
        "schema": _PROFILE_SCHEMA,
        "version": version,
        "fail_fast": fail_fast,
        "stages": stages,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def canonical_tool_versions(
    values: ToolVersionInput | None,
) -> tuple[tuple[str, str], ...]:
    """Normalize tool versions into a sorted, hashable tuple."""
    if values is None:
        return ()
    pairs: Iterable[tuple[object, object]]
    if isinstance(values, Mapping):
        mapping = cast("Mapping[object, object]", values)
        pairs = ((name, version) for name, version in mapping.items())
    else:
        pairs = cast("Iterable[tuple[object, object]]", values)
    normalized: list[tuple[str, str]] = []
    try:
        for raw_name, raw_version in pairs:
            name = _required_text(raw_name, "tool name")
            version = _required_text(raw_version, "tool version")
            normalized.append((name, version))
    except TypeError, ValueError:
        _invalid("tool_versions must contain name/version pairs", field="tool_versions")
    normalized.sort(key=lambda pair: pair[0].encode("utf-8"))
    for earlier, later in zip(normalized, normalized[1:], strict=False):
        if earlier[0] == later[0]:
            _invalid("tool_versions contains duplicate tool names", field="tool_versions")
    return tuple(normalized)


def make_receipt(
    result: GateVerificationResult,
    *,
    job_id: str,
    request: GateBlastRequest,
    receipt_id: str | None = None,
) -> GateReceipt:
    """Build the successful receipt for an already-verified result."""
    verified_oid = result.verified_oid
    if not isinstance(verified_oid, str) or not verified_oid:
        raise ValueError("a successful receipt needs a verified commit OID")
    return GateReceipt(
        receipt_id=receipt_id or _receipt_id(),
        job_id=job_id,
        project_id=request.project_id,
        key=request.key,
        requested_oid=result.requested_oid,
        verified_oid=verified_oid,
        exit_code=result.exit_code,
        log=_bounded_log(result.log),
    )


def _verified_result(result: GateVerificationResult, target_oid: str) -> bool:
    """Apply the mandatory S05 predicate before a green receipt is stored."""
    verdict = result.verdict
    requested_oid = cast("object", result.requested_oid)
    verified_oid = cast("object", result.verified_oid)
    code = cast("object", result.exit_code)
    return (
        verdict == "passed"
        and isinstance(code, int)
        and not isinstance(code, bool)
        and code == 0
        and isinstance(requested_oid, str)
        and requested_oid == target_oid
        and isinstance(verified_oid, str)
        and verified_oid == target_oid
    )


def _failed_result(target_oid: str, error: Exception) -> GateVerificationResult:
    """Turn a verifier failure into a terminal job result without a receipt."""
    return _FailureResult(
        requested_oid=target_oid,
        verified_oid=None,
        verdict="failed",
        exit_code=1,
        log=_bounded_log(f"{type(error).__name__}: {error}"),
    )


@dataclass(frozen=True, slots=True)
class _FailureResult:
    requested_oid: str
    verified_oid: str | None
    verdict: GateVerdict
    exit_code: int
    log: str


async def _resolve_state_hash(source: StateHashSource, target_oid: str) -> str:
    value = source(target_oid)
    if inspect.isawaitable(value):
        value = await value
    return _required_text(value, "state_hash")


async def _resolve_tool_versions(
    source: ToolVersionSource,
    profile: VerifiedCiProfile,
) -> ToolVersionInput:
    value = source(profile)
    if inspect.isawaitable(value):
        value = await value
    return value


def _profile_tool_versions(profile: VerifiedCiProfile) -> ToolVersionInput:
    raw: object = getattr(profile, "tool_versions", None)
    if raw is None:
        raw = getattr(profile, "toolchain", None)
    if raw is None:
        return {}
    return cast("ToolVersionInput", raw)


def _stage_documents(profile: VerifiedCiProfile) -> list[JsonValue]:
    stages = getattr(profile, "stages", None)
    if stages is None:
        _invalid("profile must expose stages", field="profile")
    documents: list[JsonValue] = []
    for stage in cast("Iterable[object]", stages):
        documents.append(
            {
                "name": _required_text(getattr(stage, "name", None), "stage name"),
                "stack": _required_text(getattr(stage, "stack", None), "stage stack"),
                "argv": _argv(getattr(stage, "argv", None)),
                "sandbox": _required_text(getattr(stage, "sandbox", None), "stage sandbox"),
            }
        )
    return documents


def _argv(value: object) -> list[JsonValue]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        _invalid("stage argv must be a sequence of strings", field="profile")
    argv: list[JsonValue] = []
    for item in value:
        argv.append(_required_text(item, "stage argument"))
    if not argv:
        _invalid("stage argv must not be empty", field="profile")
    return argv


def _profile_int(profile: VerifiedCiProfile, name: str) -> int:
    value: object = getattr(profile, name, None)
    if not isinstance(value, int) or isinstance(value, bool):
        _invalid(f"profile {name} must be an integer", field="profile")
    return value


def _profile_bool(profile: VerifiedCiProfile, name: str) -> bool:
    value: object = getattr(profile, name, None)
    if not isinstance(value, bool):
        _invalid(f"profile {name} must be a boolean", field="profile")
    return value


def _authorize(principal: Principal, project_id: object) -> str:
    raw: object = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("principal must name a confirmed project", field="project_id")
    project = raw
    access = getattr(principal, "project_ids", None)
    if access is not None and project not in access:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot enqueue a gate for project {project}",
            details={"check": "project", "project_id": project},
        )
    if not isinstance(project_id, str) or project_id != project:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"gate writer for project {project_id!r} cannot serve {project}",
            details={"check": "project", "project_id": project},
        )
    return project


def _exact_oid(value: object) -> str:
    if not isinstance(value, str) or len(value) not in {40, 64}:
        _invalid(
            "target_oid must be an exact 40- or 64-character commit OID",
            field="target_oid",
        )
    if value != value.strip() or any(char not in _HEX for char in value):
        _invalid(
            "target_oid must be a lowercase hexadecimal commit OID",
            field="target_oid",
        )
    return value


def _validated_timeout(value: object) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or float(value) <= 0.0
    ):
        _invalid("timeout must be a positive number of seconds", field="timeout")
    return float(value)


def _required_text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        _invalid(f"{what} must be a non-empty string", field=what)
    return value


def _bounded_log(value: object) -> str:
    text = value if isinstance(value, str) else ""
    return text[:_MAX_LOG]


def _receipt_id() -> str:
    return f"rcp_{uuid.uuid7().hex}"


def _spawn_task(coroutine: Awaitable[None]) -> asyncio.Task[None]:
    return asyncio.create_task(cast("Coroutine[object, object, None]", coroutine))


def _invalid(message: str, *, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"field": field},
    )


__all__ = [
    "EnqueueGateBlast",
    "GateBlastRequest",
    "GateBlastUnitOfWork",
    "GateCacheKey",
    "GateJobRef",
    "GateReceipt",
    "GateStatus",
    "GateVerdict",
    "GateVerificationResult",
    "GateVerifier",
    "Principal",
    "StateHashSource",
    "ToolVersionInput",
    "ToolVersionSource",
    "canonical_tool_versions",
    "enqueue",
    "make_receipt",
    "profile_digest",
]
