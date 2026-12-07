"""G8 quality gate: receipt, local CI, analyzer provenance, Canvas, and Vault.

One fixed candidate runs the whole quality lane. A temporary Git repository
plays the PL-2 fixture: the same source/test/config tree is verified once, a
later commit adds only the declared report, and only then are the source, the
contract test, the gate manifest, and the analyzer tool version changed. The
report-only commit must reuse the stored receipt while each other change must
ask for a new job.

The same candidate runs an allowlisted local CI profile through the real
``AnalysisProfileRunner`` subprocess boundary. Four stages emit the published
ruff, cargo, dotnet, and tsc documents, so the recorded provenance is both the
direct parser identity and the identity observed after a CI stage and its
bounded output.

Canvas export is rendered twice, including an L2 attempt and a dangling edge,
and must be byte-identical. The Vault lane keeps two competing note revisions
byte-for-byte, proves the ``VAULT_SYNC_CONFLICT`` decision, and checks the I25
writer on an identical export and on an external edit between read and write.
One thousand warmed receipt lookups are timed separately from the Git tree
hash; p50 is compared with the 0.1 ms goal.

Evidence is written to ``G8_EVIDENCE_DIR/g8_provenance.json``, with the Canvas
and both note revisions beside it, when that variable is set. Otherwise the
files stay under ``tmp_path``. The gate command is::

    python -m pytest tests/acceptance/g8 tests/release/test_g8_quality.py -q
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import sysconfig
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import cast

import pytest

from application.interfaces.outbound.analysis_target import AnalysisTarget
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
from application.use_cases.poll_gate_job import PollGateJob
from application.use_cases.run_ci_profile import RunCiProfile
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.quality.actionable_finding import ActionableFinding
from domain.quality.ci_profile_report_dto import CiRunStatus
from infrastructure.git.state_hash_calculator import (
    ArtifactMatcher,
    TreeEntry,
    hash_state,
)
from infrastructure.quality.analysis_profile_runner import AnalysisProfileRunner
from infrastructure.quality.ci_profile import CiProfileParser
from infrastructure.quality.diagnostic_fixtures import (
    DIAGNOSTIC_FIXTURES,
    DiagnosticFixture,
)
from infrastructure.quality.finding_parser import FindingParser
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio
from infrastructure.vault.canvas_exporter import (
    CanvasEdge,
    CanvasGraph,
    CanvasNode,
    render_canvas,
)
from infrastructure.vault.vault_reconciler import (
    ContentDigest,
    NoteRevision,
    ReconcileKind,
    reconcile,
)
from infrastructure.vault.vault_writer import WriteKind, replace_note

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_PROJECT = "prj_g8_quality"
_OTHER_PROJECT = "prj_g8_foreign"
_OID_RE = re.compile(r"^[0-9a-f]{40}$")
_LOOKUP_REPEATS = 1000
_LOOKUP_TARGET_MS = 0.1
_HASH_REPEATS = 100
_CI_DEADLINE_SECONDS = 30.0
_ARTIFACTS = ArtifactMatcher(("reports/PL-2.md",))

_PLAN_SOURCE = b"def plan(value: int) -> int:\n    return value + 1\n"
_PLAN_REPORT = b"# PL-2 quality report\n\nGate Blast passed.\n"
_PLAN_TEST = b"from src.plan import plan\n\ndef test_plan() -> None:\n    assert plan(1) == 2\n"
_PLAN_CONFIG = b"[ci]\nversion = 1\nfail_fast = false\n"
_PLAN_SOURCE_EDIT = b"def plan(value: int) -> int:\n    return value + 2\n"
_PLAN_TEST_EDIT = (
    b"from src.plan import plan\n\ndef test_plan() -> None:\n    assert plan(2) == 3\n"
)
_PLAN_CONFIG_EDIT = b"[ci]\nversion = 1\nfail_fast = true\n"

_VAULT_BASE = (
    b"---\r\n"
    b"slug: index-strategy\r\n"
    b"revision: 2\r\n"
    b"status: in_progress\r\n"
    b"---\r\n"
    b"\r\n"
    b"## User notes\r\n"
    b"Keep this paragraph unchanged.\r\n"
    b"\r\n"
    b"<!-- aconsole:managed:start -->\r\n"
    b"Revision 2. Linked node a.\r\n"
    b"<!-- aconsole:managed:end -->\r\n"
)
_VAULT_LOCAL = _VAULT_BASE.replace(
    b"Keep this paragraph unchanged.\r\n",
    b"Keep this paragraph unchanged.\r\nA vault-only paragraph.\r\n",
)
_VAULT_REMOTE = _VAULT_BASE.replace(
    b"Revision 2. Linked node a.\r\n",
    b"Revision 3. Linked node a and b.\r\n",
)
_VAULT_EXTERNAL = _VAULT_BASE.replace(
    b"Keep this paragraph unchanged.\r\n",
    b"Keep this paragraph unchanged.\r\nAn external editor paragraph.\r\n",
)
_VAULT_LOCAL_REF = "vault:projects/prj_g8_quality/index-strategy.md"
_VAULT_REMOTE_REF = "db:prj_g8_quality/index-strategy@3"

_CI_SCRIPT = (
    "import pathlib,sys; "
    "payload=pathlib.Path(sys.argv[1]).read_bytes(); "
    "sys.stdout.buffer.write(payload); "
    "raise SystemExit(int(sys.argv[2]))"
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    project_ids: frozenset[str] = frozenset({_PROJECT})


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
class _Result:
    requested_oid: str
    verified_oid: str | None
    verdict: GateVerdict
    exit_code: int
    log: str = ""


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


@dataclass(frozen=True, slots=True)
class _Policy:
    programs: frozenset[str]
    sandboxes: frozenset[str] = frozenset({"bwrap_ro"})

    def allowed_programs(self) -> frozenset[str]:
        return self.programs

    def allowed_sandboxes(self) -> frozenset[str]:
        return self.sandboxes


class _Verifier:
    def __init__(
        self,
        *,
        gate: asyncio.Event | None = None,
        started: asyncio.Event | None = None,
    ) -> None:
        self.calls: int = 0
        self.oids: list[str] = []
        self._gate: asyncio.Event | None = gate
        self._started: asyncio.Event = started or asyncio.Event()

    async def verify(
        self,
        profile: VerifiedCiProfile,
        *,
        checkout_oid: str,
        deadline: float,
    ) -> _Result:
        del profile
        self.calls += 1
        self.oids.append(checkout_oid)
        _ = self._started.set()
        if self._gate is not None:
            _ = await self._gate.wait()
        assert deadline > 0.0
        return _Result(checkout_oid, checkout_oid, "passed", 0, "local gate passed")


class _GateStore:
    """An atomic in-memory rendition of the I15 writer contract."""

    def __init__(self, project_id: str = _PROJECT) -> None:
        self._project_id: str = project_id
        self._lock: asyncio.Lock = asyncio.Lock()
        self.jobs: dict[str, _JobRecord] = {}
        self.receipts: dict[GateCacheKey, GateReceipt] = {}
        self.active: dict[GateCacheKey, str] = {}
        self.reserve_calls: int = 0
        self.finalize_calls: int = 0

    @property
    def project_id(self) -> str:
        return self._project_id

    def find_receipt(self, key: GateCacheKey) -> GateReceipt | None:
        """The warm lookup measured by the release gate."""
        return self.receipts.get(key)

    async def reserve(self, request: GateBlastRequest) -> GateJobRef:
        self.reserve_calls += 1
        async with self._lock:
            receipt = self.find_receipt(request.key)
            if receipt is not None:
                record = self.jobs[receipt.job_id]
                return record.ref(created=False)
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
            record.status = _final_status(result, receipt)
            record.receipt = receipt
            record.verified_oid = result.verified_oid
            record.exit_code = result.exit_code
            if receipt is not None:
                self.receipts[record.request.key] = receipt
            _ = self.active.pop(record.request.key, None)
            return record.ref(created=False)

    def find_scoped(self, project_id: str, job_id: str) -> GateJobRef | None:
        if project_id != self._project_id:
            return None
        record = self.jobs.get(job_id)
        return None if record is None else record.ref(created=False)


class _LocalLauncher:
    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        async with asyncio.timeout_at(deadline):
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=target.worktree,
                stdin=stdio.stdin,
                stdout=stdio.stdout,
                stderr=stdio.stderr,
                start_new_session=True,
            )


def _final_status(
    result: GateVerificationResult,
    receipt: GateReceipt | None,
) -> GateStatus:
    if receipt is not None:
        return "passed"
    if result.verdict == "timeout":
        return "timeout"
    return "failed"


def _profile(
    *,
    tool_versions: Mapping[str, str] | None = None,
) -> _Profile:
    return _Profile(
        version=1,
        fail_fast=False,
        stages=(
            _Stage("lint", "python", ("ruff", "check", "src"), "bwrap_ro"),
            _Stage("tests", "python", ("pytest", "-q"), "bwrap_ro"),
        ),
        tool_versions={"pytest": "8.3.0", "python": "3.15.1"}
        if tool_versions is None
        else tool_versions,
    )


def _git_environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment.update(
        {
            "GIT_AUTHOR_NAME": "AConsole G8",
            "GIT_AUTHOR_EMAIL": "g8@example.invalid",
            "GIT_COMMITTER_NAME": "AConsole G8",
            "GIT_COMMITTER_EMAIL": "g8@example.invalid",
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000",
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    return environment


def _git(repo: Path, *arguments: str) -> str:
    completed = subprocess.run(
        [
            "git",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *arguments,
        ],
        cwd=repo,
        env=_git_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr.strip() or "git command failed")
    return completed.stdout


def _commit(repo: Path, files: Mapping[str, bytes], message: str) -> str:
    for relative, payload in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        _ = target.write_bytes(payload)
    _ = _git(repo, "add", "-A")
    _ = _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _tree_entries(repo: Path, revision: str) -> tuple[TreeEntry, ...]:
    output = _git(repo, "ls-tree", "-r", "-z", "--full-tree", revision)
    entries: list[TreeEntry] = []
    for record in output.split("\0"):
        if not record:
            continue
        metadata, path = record.split("\t", 1)
        mode, kind, oid = metadata.split(" ", 2)
        entries.append(TreeEntry(path, mode, oid, kind))
    return tuple(entries)


def _state_hash(repo: Path, revision: str) -> str:
    return hash_state(_tree_entries(repo, revision), _ARTIFACTS)


def _identity(finding: ActionableFinding) -> tuple[str, str, str, str, str, int, int, str]:
    return (
        finding.tool,
        finding.category.value,
        finding.severity.value,
        finding.rule,
        finding.path,
        finding.line_start,
        finding.col_start,
        finding.message,
    )


def _expected_identity(sample: DiagnosticFixture) -> tuple[str, str, str, str, str, int, int, str]:
    tool, category, severity, rule, path, line, column, message = sample.expected
    return (tool, category.value, severity.value, rule, path, line, column, message)


def _percentile_ms(samples: Sequence[int], percent: float) -> float:
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, math.ceil(percent / 100.0 * len(ordered)) - 1))
    return ordered[index] / 1_000_000.0


def _timings(samples: Sequence[int]) -> dict[str, object]:
    return {
        "samples": len(samples),
        "p50_ms": round(_percentile_ms(samples, 50.0), 6),
        "p95_ms": round(_percentile_ms(samples, 95.0), 6),
        "min_ms": round(min(samples) / 1_000_000.0, 6),
        "max_ms": round(max(samples) / 1_000_000.0, 6),
    }


def _receipt_data(receipt: GateReceipt) -> dict[str, object]:
    return {
        "receipt_id": receipt.receipt_id,
        "job_id": receipt.job_id,
        "project_id": receipt.project_id,
        "state_hash": receipt.state_hash,
        "profile_digest": receipt.profile_digest,
        "tool_versions": [list(pair) for pair in receipt.tool_versions],
        "requested_oid": receipt.requested_oid,
        "verified_oid": receipt.verified_oid,
        "exit_code": receipt.exit_code,
    }


def _job_data(ref: GateJobRef) -> dict[str, object]:
    return {
        "job_id": ref.job_id,
        "status": ref.status,
        "created": ref.created,
        "target_oid": ref.target_oid,
        "verified_oid": ref.verified_oid,
        "receipt_id": None if ref.receipt is None else ref.receipt.receipt_id,
        "state_hash": ref.state_hash,
        "profile_digest": ref.profile_digest,
        "tool_versions": [list(pair) for pair in ref.tool_versions],
    }


def _job_lifecycle(initial: GateJobRef, final: GateJobRef) -> dict[str, object]:
    data = _job_data(final)
    data["created"] = initial.created
    data["initial_status"] = initial.status
    return data


async def _pl2_lane(root: Path) -> dict[str, object]:
    repo = root / "pl2"
    repo.mkdir(parents=True)
    _ = _git(repo, "init", "-q", "-b", "main")
    first_oid = _commit(
        repo,
        {
            "src/plan.py": _PLAN_SOURCE,
            "tests/test_plan.py": _PLAN_TEST,
            "gate.toml": _PLAN_CONFIG,
        },
        "PL-2 verified source",
    )
    report_oid = _commit(
        repo,
        {"reports/PL-2.md": _PLAN_REPORT},
        "PL-2 declared report",
    )
    source_oid = _commit(
        repo,
        {"src/plan.py": _PLAN_SOURCE_EDIT},
        "PL-2 source edit",
    )
    test_oid = _commit(
        repo,
        {"tests/test_plan.py": _PLAN_TEST_EDIT},
        "PL-2 contract test edit",
    )
    config_oid = _commit(
        repo,
        {"gate.toml": _PLAN_CONFIG_EDIT},
        "PL-2 gate manifest edit",
    )
    for oid in (first_oid, report_oid, source_oid, test_oid, config_oid):
        assert _OID_RE.fullmatch(oid)

    state_first = _state_hash(repo, first_oid)
    state_report = _state_hash(repo, report_oid)
    state_source = _state_hash(repo, source_oid)
    state_test = _state_hash(repo, test_oid)
    state_config = _state_hash(repo, config_oid)
    assert state_report == state_first
    assert len({state_first, state_source, state_test, state_config}) == 4

    gate = asyncio.Event()
    started = asyncio.Event()
    verifier = _Verifier(gate=gate, started=started)
    store = _GateStore()
    profile_v1 = _profile()
    profile_v2 = _profile(
        tool_versions={"pytest": "9.0.0", "python": "3.15.1"},
    )
    use_case = EnqueueGateBlast(
        store,
        verifier,
        state_hash=lambda oid: _state_hash(repo, oid),
        timeout=5.0,
    )
    principal = _Principal()
    first = await use_case.enqueue(principal, first_oid, profile_v1)
    assert first.created is True
    assert first.status == "running"
    _ = await asyncio.wait_for(started.wait(), 5.0)

    poller = PollGateJob(store)
    running = await poller.poll(principal, first.job_id)
    assert running.status == "running"
    assert running.receipt is None
    assert running.target_oid == first_oid

    gate.set()
    finished = await asyncio.wait_for(use_case.wait(first.job_id), 5.0)
    assert finished is not None and finished.receipt is not None
    receipt_v1 = finished.receipt
    assert receipt_v1.verified_oid == first_oid
    passed = await poller.poll(principal, first.job_id)
    assert passed.status == "passed"
    assert passed.receipt_id == receipt_v1.receipt_id
    assert passed.verified_oid == first_oid

    repeated = await use_case.enqueue(principal, report_oid, profile_v1)
    assert repeated.created is False
    assert repeated.job_id == first.job_id
    assert repeated.receipt == receipt_v1
    assert repeated.receipt is not None
    assert repeated.receipt.requested_oid == first_oid
    assert repeated.receipt.verified_oid == first_oid
    assert repeated.state_hash == state_first
    assert verifier.calls == 1

    source_job = await use_case.enqueue(principal, source_oid, profile_v1)
    assert source_job.created is True
    assert source_job.job_id != first.job_id
    assert source_job.state_hash == state_source
    assert source_job.state_hash != state_first
    source_done = await asyncio.wait_for(use_case.wait(source_job.job_id), 5.0)
    assert source_done is not None and source_done.receipt is not None
    assert source_done.receipt.verified_oid == source_oid

    test_job = await use_case.enqueue(principal, test_oid, profile_v1)
    assert test_job.created is True
    assert test_job.state_hash == state_test
    test_done = await asyncio.wait_for(use_case.wait(test_job.job_id), 5.0)
    assert test_done is not None and test_done.receipt is not None

    config_job = await use_case.enqueue(principal, config_oid, profile_v1)
    assert config_job.created is True
    assert config_job.state_hash == state_config
    config_done = await asyncio.wait_for(use_case.wait(config_job.job_id), 5.0)
    assert config_done is not None and config_done.receipt is not None

    tool_job = await use_case.enqueue(principal, report_oid, profile_v2)
    assert tool_job.created is True
    assert tool_job.job_id not in {first.job_id, source_job.job_id}
    assert tool_job.state_hash == state_first
    assert tool_job.profile_digest == first.profile_digest
    assert tool_job.tool_versions != first.tool_versions
    tool_done = await asyncio.wait_for(use_case.wait(tool_job.job_id), 5.0)
    assert tool_done is not None and tool_done.receipt is not None
    assert tool_done.receipt.verified_oid == report_oid

    stale = await use_case.enqueue(principal, report_oid, profile_v1)
    assert stale.created is False
    assert stale.receipt == receipt_v1
    current = await use_case.enqueue(principal, report_oid, profile_v2)
    assert current.created is False
    assert current.receipt == tool_done.receipt
    assert current.receipt != stale.receipt

    with pytest.raises(AconsoleError) as foreign:
        _ = await PollGateJob(store).poll(
            _Principal(_OTHER_PROJECT, frozenset({_OTHER_PROJECT})),
            first.job_id,
        )
    assert foreign.value.code is ErrorCode.INGEST_UNAUTHORIZED
    with pytest.raises(AconsoleError) as missing:
        _ = await poller.poll(principal, "job_foreign")
    assert missing.value.code is ErrorCode.INVALID_PARAMS

    entries = _tree_entries(repo, first_oid)
    hash_samples: list[int] = []
    for _ in range(_HASH_REPEATS):
        before = time.perf_counter_ns()
        observed = hash_state(entries, _ARTIFACTS)
        hash_samples.append(time.perf_counter_ns() - before)
        assert observed == state_first

    key = GateCacheKey(
        state_hash=state_first,
        profile_digest=receipt_v1.profile_digest,
        tool_versions=receipt_v1.tool_versions,
    )
    assert store.find_receipt(key) == receipt_v1
    lookup_samples: list[int] = []
    for _ in range(_LOOKUP_REPEATS):
        before = time.perf_counter_ns()
        found = store.find_receipt(key)
        lookup_samples.append(time.perf_counter_ns() - before)
        assert found == receipt_v1
    lookup = _timings(lookup_samples)
    assert cast("float", lookup["p50_ms"]) <= _LOOKUP_TARGET_MS

    return {
        "repository": str(repo),
        "artifacts": list(_ARTIFACTS.paths),
        "commits": {
            "verified": first_oid,
            "report_only": report_oid,
            "source_edit": source_oid,
            "test_edit": test_oid,
            "config_edit": config_oid,
        },
        "state_hashes": {
            "verified": state_first,
            "report_only": state_report,
            "source_edit": state_source,
            "test_edit": state_test,
            "config_edit": state_config,
        },
        "receipt": _receipt_data(receipt_v1),
        "jobs": {
            "first": _job_lifecycle(first, finished),
            "report_only": _job_lifecycle(repeated, repeated),
            "source_edit": _job_lifecycle(source_job, source_done),
            "test_edit": _job_lifecycle(test_job, test_done),
            "config_edit": _job_lifecycle(config_job, config_done),
            "tool_version": _job_lifecycle(tool_job, tool_done),
        },
        "poll": {
            "running": running.status,
            "passed": passed.status,
            "foreign_code": foreign.value.code.value,
            "missing_code": missing.value.code.value,
        },
        "verifier_calls": verifier.calls,
        "reserve_calls": store.reserve_calls,
        "finalize_calls": store.finalize_calls,
        "lookup": lookup,
        "git_hash": _timings(hash_samples),
        "lookup_repeats": _LOOKUP_REPEATS,
        "lookup_target_ms": _LOOKUP_TARGET_MS,
    }


def _ci_document(sample: DiagnosticFixture, root: Path) -> bytes:
    text = sample.document
    if sample.tool == "dotnet":
        text = text.replace("C:\\\\work", str(root))
    else:
        text = text.replace("/work", str(root))
    return text.encode("utf-8")


def _target(value: AnalysisTarget) -> ExecutionTarget:
    return build_target(
        "analysis",
        Path(value.worktree),
        runtime_mounts=(),
        allowed_programs=frozenset({sys.executable}),
    )


def _manifest(stages: Sequence[tuple[str, tuple[str, ...]]]) -> str:
    lines = ["[ci]", "version = 1", "fail_fast = false", ""]
    for name, argv in stages:
        rendered = ", ".join(json.dumps(item) for item in argv)
        lines.extend(
            [
                "[[ci.stages]]",
                f"name = {json.dumps(name)}",
                'stack = "python"',
                f"argv = [{rendered}]",
                'sandbox = "bwrap_ro"',
                "",
            ]
        )
    return "\n".join(lines)


async def _local_ci_lane(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    script = root / "emit.py"
    _ = script.write_text(_CI_SCRIPT, encoding="utf-8")
    empty = root / "empty.txt"
    _ = empty.write_bytes(b"")

    stages: list[tuple[str, tuple[str, ...]]] = []
    documents: dict[str, Path] = {}
    for sample in DIAGNOSTIC_FIXTURES:
        document = root / f"{sample.tool}.json"
        _ = document.write_bytes(_ci_document(sample, root))
        documents[sample.tool] = document
        stages.append(
            (
                sample.tool,
                (sys.executable, str(script), str(document), "1"),
            )
        )
    stages.append(("tests", (sys.executable, str(script), str(empty), "0")))

    manifest = _manifest(stages)
    profile = CiProfileParser.parse(manifest, _Policy(frozenset({sys.executable})))
    target = AnalysisTarget(str(root))
    runner = AnalysisProfileRunner(_LocalLauncher(), _target)
    loop = asyncio.get_running_loop()
    report = await RunCiProfile(runner).execute(
        profile,
        target=target,
        deadline=loop.time() + _CI_DEADLINE_SECONDS,
    )

    assert report.status is CiRunStatus.FAILED
    assert tuple(stage.name for stage in report.stages) == (
        "ruff",
        "cargo",
        "dotnet",
        "tsc",
        "tests",
    )
    provenance: list[dict[str, object]] = []
    by_name = {stage.name: stage for stage in report.stages}
    for sample in DIAGNOSTIC_FIXTURES:
        direct = FindingParser.parse(sample.document, project_root=sample.project_root)
        assert len(direct) == 1
        assert _identity(direct[0]) == _expected_identity(sample)
        stage = by_name[sample.tool]
        assert stage.status is CiRunStatus.FAILED
        assert stage.exit_code == 1
        assert len(stage.findings) == 1
        assert _identity(stage.findings[0]) == _expected_identity(sample)
        provenance.append(
            {
                "tool": sample.tool,
                "origin": sample.origin,
                "document_sha256": hashlib.sha256(sample.document.encode()).hexdigest(),
                "expected": list(_expected_identity(sample)),
                "direct": list(_identity(direct[0])),
                "ci": list(_identity(stage.findings[0])),
                "stage_status": stage.status.value,
                "stage_exit_code": stage.exit_code,
            }
        )
    tests = by_name["tests"]
    assert tests.status is CiRunStatus.PASSED
    assert tests.exit_code == 0
    assert tests.findings == ()
    return {
        "root": str(root),
        "manifest": manifest,
        "manifest_sha256": hashlib.sha256(manifest.encode()).hexdigest(),
        "profile_digest_source": [
            stage.name + " " + " ".join(stage.argv) for stage in profile.stages
        ],
        "report_status": report.status.value,
        "stages": [
            {
                "name": stage.name,
                "status": stage.status.value,
                "exit_code": stage.exit_code,
                "output_sha256": hashlib.sha256(stage.output.encode()).hexdigest(),
                "findings": [list(_identity(finding)) for finding in stage.findings],
            }
            for stage in report.stages
        ],
        "provenance": provenance,
    }


def _canvas_graph(*, reverse: bool = False) -> CanvasGraph:
    nodes = [
        CanvasNode(key="L0-quality", level=0, display_name="Quality lane"),
        CanvasNode(key="a", level=1, display_name="Blast radius", parent_key="L0-quality"),
        CanvasNode(key="b", level=1, display_name="Gate receipt", parent_key="L0-quality"),
        CanvasNode(key="c", level=1, display_name="Canvas export", parent_key="L0-quality"),
        CanvasNode(key="att_g8_l2", level=2, display_name="L2 attempt"),
    ]
    edges = [
        CanvasEdge(source="a", target="b"),
        CanvasEdge(source="b", target="att_g8_l2"),
        CanvasEdge(source="c", target="missing"),
    ]
    if reverse:
        nodes.reverse()
        edges.reverse()
    return CanvasGraph(
        nodes=nodes,
        edges=edges,
        attempts=("att_g8_l2", "execution history is not part of the note graph"),
    )


def _canvas_lane() -> tuple[dict[str, object], bytes]:
    first = render_canvas(_canvas_graph())
    second = render_canvas(_canvas_graph())
    reversed_input = render_canvas(_canvas_graph(reverse=True))
    assert first == second == reversed_input
    assert first.endswith(b"\n") and not first.endswith(b"\n\n")
    document = cast("dict[str, object]", json.loads(first))
    nodes = cast("list[dict[str, object]]", document["nodes"])
    edges = cast("list[dict[str, object]]", document["edges"])
    ids = [cast("str", node["id"]) for node in nodes]
    assert "att_g8_l2" not in ids
    assert "missing" not in ids
    assert "L2 attempt" not in first.decode("utf-8")
    assert [(edge["fromNode"], edge["toNode"]) for edge in edges] == [("a", "b")]
    return (
        {
            "nodes": ids,
            "edges": [["a", "b"]],
            "sha256": hashlib.sha256(first).hexdigest(),
            "bytes": len(first),
            "repeat_identical": True,
        },
        first,
    )


def _note_revision(payload: bytes, reference: str) -> NoteRevision:
    return NoteRevision(
        content=payload,
        digest=ContentDigest.of(payload),
        reference=reference,
    )


def _version_data(payload: bytes, reference: str) -> dict[str, object]:
    return {
        "reference": reference,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "content_base64": base64.b64encode(payload).decode("ascii"),
        "text": payload.decode("utf-8"),
    }


def _vault_lane(root: Path) -> tuple[dict[str, object], bytes, bytes]:
    root.mkdir(parents=True)
    base = ContentDigest.of(_VAULT_BASE)
    local = _note_revision(_VAULT_LOCAL, _VAULT_LOCAL_REF)
    remote = _note_revision(_VAULT_REMOTE, _VAULT_REMOTE_REF)
    decision = reconcile(base, local, remote)

    assert decision.kind is ReconcileKind.CONFLICT
    assert decision.error is not None
    assert decision.error.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert decision.local.content == _VAULT_LOCAL
    assert decision.remote.content == _VAULT_REMOTE
    conflict_document = decision.conflict_document
    assert _VAULT_LOCAL in conflict_document
    assert _VAULT_REMOTE in conflict_document

    noop_path = root / "noop.md"
    _ = noop_path.write_bytes(_VAULT_BASE)
    _ = os.utime(noop_path, ns=(1_600_000_000_123_456_789, 1_600_000_000_123_456_789))
    noop_before = noop_path.stat()
    noop = replace_note(noop_path, base, _VAULT_BASE)
    noop_after = noop_path.stat()
    assert noop.kind is WriteKind.UNCHANGED
    assert noop_after.st_mtime_ns == noop_before.st_mtime_ns
    assert noop_after.st_ino == noop_before.st_ino
    assert noop_path.read_bytes() == _VAULT_BASE

    external_path = root / "external.md"
    _ = external_path.write_bytes(_VAULT_EXTERNAL)
    conflict = replace_note(external_path, base, _VAULT_REMOTE)
    assert conflict.kind is WriteKind.CONFLICT
    assert conflict.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert external_path.read_bytes() == _VAULT_EXTERNAL

    return (
        {
            "decision": decision.kind.value,
            "code": decision.error.code.value,
            "base": _version_data(_VAULT_BASE, "base"),
            "local": _version_data(_VAULT_LOCAL, _VAULT_LOCAL_REF),
            "remote": _version_data(_VAULT_REMOTE, _VAULT_REMOTE_REF),
            "references": list(decision.references),
            "conflict_document_sha256": hashlib.sha256(conflict_document).hexdigest(),
            "identical_write": {
                "kind": noop.kind.value,
                "mtime_ns": noop_after.st_mtime_ns,
                "inode": noop_after.st_ino,
            },
            "external_write": {
                "kind": conflict.kind.value,
                "code": conflict.code.value,
                "external_bytes_preserved": external_path.read_bytes() == _VAULT_EXTERNAL,
            },
        },
        _VAULT_LOCAL,
        _VAULT_REMOTE,
    )


def _candidate() -> dict[str, object]:
    tree = os.environ.get("G8_TREE_ID") or _git(_REPO, "rev-parse", "HEAD^{tree}").strip()
    head = _git(_REPO, "rev-parse", "HEAD").strip()
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": os.environ.get("G8_BUILD_ID") or tree,
        "cwd": str(_APP),
    }


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "python_full": sys.version.replace("\n", " "),
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "platform": os.uname().release,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
    }


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _assert_evidence(evidence: dict[str, object]) -> None:
    candidate = cast("dict[str, object]", evidence["candidate"])
    assert _OID_RE.fullmatch(cast("str", candidate["git_head"]))
    pl2 = cast("dict[str, object]", evidence["pl2"])
    hashes = cast("dict[str, object]", pl2["state_hashes"])
    assert hashes["report_only"] == hashes["verified"]
    assert hashes["source_edit"] != hashes["verified"]
    assert hashes["test_edit"] != hashes["verified"]
    assert hashes["config_edit"] != hashes["verified"]
    jobs = cast("dict[str, object]", pl2["jobs"])
    assert cast("dict[str, object]", jobs["report_only"])["created"] is False
    for name in ("source_edit", "test_edit", "config_edit", "tool_version"):
        assert cast("dict[str, object]", jobs[name])["created"] is True
    lookup = cast("dict[str, object]", pl2["lookup"])
    assert cast("int", lookup["samples"]) == _LOOKUP_REPEATS
    assert cast("float", lookup["p50_ms"]) <= _LOOKUP_TARGET_MS
    ci = cast("dict[str, object]", evidence["local_ci"])
    assert len(cast("list[object]", ci["provenance"])) == 4
    canvas = cast("dict[str, object]", evidence["canvas"])
    assert canvas["repeat_identical"] is True
    vault = cast("dict[str, object]", evidence["vault"])
    assert vault["decision"] == ReconcileKind.CONFLICT.value


@pytest.mark.thread_unsafe
def test_g8_quality_gate(tmp_path: Path) -> None:
    """Run the whole G8 quality lane on one candidate and persist evidence."""
    evidence_dir = Path(os.environ.get("G8_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)

    pl2 = asyncio.run(_pl2_lane(tmp_path / "pl2"))
    local_ci = asyncio.run(_local_ci_lane(tmp_path / "local-ci"))
    canvas, canvas_payload = _canvas_lane()
    vault, vault_local, vault_remote = _vault_lane(tmp_path / "vault")
    evidence: dict[str, object] = {
        "gate": "G8",
        "candidate": _candidate(),
        "environment": _environment(),
        "pl2": pl2,
        "local_ci": local_ci,
        "canvas": canvas,
        "vault": vault,
        "target_p50_ms": _LOOKUP_TARGET_MS,
    }

    _ = (evidence_dir / "canvas.json").write_bytes(canvas_payload)
    _ = (evidence_dir / "vault-local.md").write_bytes(vault_local)
    _ = (evidence_dir / "vault-remote.md").write_bytes(vault_remote)
    _write_json(evidence_dir / "g8_provenance.json", evidence)
    _assert_evidence(evidence)
