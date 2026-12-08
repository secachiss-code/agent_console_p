"""G4 execution gate: environment, shadow Git, OIDs, tokens, and restore.

One temporary Git stand carries the trusted-runner sentinel, the staged and
unstaged checkpoint fixture, the two integration branches, and the checkpoint
used by the confirmed restore.  The live S02/S05 paths use the real
``IsolatedLauncher``; a separate check records the same verifier flow with a
substitute launcher.

Evidence is written to ``G4_EVIDENCE_DIR/g4_provenance.json`` when that
variable is set, otherwise beside ``tmp_path``.  The gate command is::

    python -m pytest tests/acceptance/g4 tests/release/test_g4_execution.py -q
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import sysconfig
import threading
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Literal, Protocol, TypeGuard, cast, final

import msgspec
import pytest

from application.interfaces.outbound.confirm_token_protocol import (
    ConsumedConfirmation,
    StoredConfirmToken,
)
from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from application.use_cases.enqueue_gate_blast import profile_digest
from application.use_cases.integrate_session import (
    IntegrateSession,
)
from application.use_cases.integrate_session import (
    action_digest as integration_digest,
)
from application.use_cases.preview_integration import (
    IntegrationPreview,
    PreviewIntegration,
)
from application.use_cases.restore_checkpoint import (
    Actor,
    Failure,
    Preview,
    RestoreCheckpoint,
    RestoreResult,
)
from application.use_cases.restore_checkpoint import (
    action_digest as restore_digest,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.git.checkpoint_engine import CheckpointEngine
from infrastructure.git.checkpoint_restore_adapter import CheckpointRestoreAdapter
from infrastructure.git.integration_preview_reader import IntegrationPreviewReader
from infrastructure.git.integration_session_writer import IntegrationSessionWriter
from infrastructure.git.trusted_git_runner import TrustedGitRunner
from infrastructure.persistence.confirm_token_store import ConfirmTokenStore
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.quality.ci_profile import CiProfile
from infrastructure.quality.ci_profile_dto import CiStage
from infrastructure.runtime.execution_target import (
    ExecutionTarget,
    MountSpec,
    build_target,
)
from infrastructure.runtime.isolated_launcher import (
    ChildStdio,
    IsolatedLauncher,
)
from infrastructure.runtime.process_wait import collect_process
from infrastructure.security.environment_fixtures import (
    matching_environment,
    undeclared_home_environment,
)
from infrastructure.security.fail_closed_inspector import FailClosedInspector
from infrastructure.security.independent_gate_verifier import (
    GateRunResult,
    IndependentGateVerifier,
)
from infrastructure.security.verifier_profile_runner import IsolatedVerifierProfileRunner

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_PROJECT = "prj_g4_gate"
_SESSION = "ses_g4_gate"
_OTHER_SESSION = "ses_g4_other"
_TAB = "tab_g4_gate"
_TARGET_REF = "refs/heads/target"
_CHECKPOINT_REF = "refs/aconsole/checkpoints/A"
_MARKER = "marker.txt"
_STAGED = "staged.txt"
_UNSTAGED = "dirty.txt"
_LOCK = ".aconsole/lock"
_GATE = "gate.py"
_PROBE = "environment_probe.py"
_ARTIFICIAL_HOME = "artificial-home"
_HOOK = "reference-transaction"
_SENTINEL = "hook-sentinel"
_COMMITTED = "committed-A\n"
_DIRTY = "dirty-B\n"
_STAGED_VALUE = "staged-A\n"
_CHECKPOINT_STAGED = "staged-A\n"
_CHECKPOINT_DIRTY = "dirty-B\n"
_RACE_TOKEN = "token-g4-race"
_RESTORE_TOKEN = "token-g4-restore"
_INTEGRATION_TOKEN = "token-g4-integration"
_RACE_DIGEST = "g4-race-action"
_NOW = 1_700_000_000_000
_TTL = 60_000
_LIMIT = 60.0
_LANES = ("s02", "s03", "s04", "s07", "s05", "s06", "s09")

_SESSION_ROWS = (
    (_SESSION, _PROJECT, "/work/g4", _NOW),
    (_OTHER_SESSION, _PROJECT, "/work/g4-other", _NOW),
)
_INSERT_SESSION = " ".join(
    (
        "INSERT INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status,",
        "workspace_removed, is_isolated_worker,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, 'active', 0, 0, ?, ?)",
    )
)
_READ_TOKEN = " ".join(
    (
        "SELECT token_id, session_id, action_digest, expires_at, consumed_at",
        "FROM confirm_tokens WHERE token_id = ?",
    )
)
_READ_AUDIT = " ".join(
    (
        "SELECT token_id, session_id, action_digest, expires_at, consumed_at",
        "FROM confirm_tokens ORDER BY token_id",
    )
)

_GATE_SOURCE = (
    "from pathlib import Path\n"
    "import sys\n"
    "\n"
    f'sys.stdout.write(Path("{_MARKER}").read_text(encoding="utf-8"))\n'
)
_PROBE_SOURCE = (
    "from __future__ import annotations\n"
    "\n"
    "import json\n"
    "import os\n"
    "from pathlib import Path\n"
    "\n"
    "facts = []\n"
    'for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():\n'
    '    head, tail = line.split(" - ", 1)\n'
    "    fields = head.split()\n"
    "    destination = fields[4].replace(r'\\040', ' ')\n"
    "    info = os.stat(destination)\n"
    "    facts.append([\n"
    "        destination,\n"
    "        tail.split()[0],\n"
    '        "ro" in fields[5].split(","),\n'
    "        [info.st_dev, info.st_ino],\n"
    "    ])\n"
    "network = os.stat('/proc/self/ns/net')\n"
    "work = os.stat('/work')\n"
    "print(json.dumps({\n"
    "    'mounts': facts,\n"
    "    'env': sorted(os.environ.items()),\n"
    "    'network': [network.st_dev, network.st_ino],\n"
    "    'cwd': os.getcwd(),\n"
    "    'work': [work.st_dev, work.st_ino],\n"
    "}))\n"
)


@dataclass(frozen=True, slots=True)
class _Clock:
    now_ms: int = _NOW

    def epoch_ms(self) -> int:
        return self.now_ms


@dataclass(frozen=True, slots=True)
class _Binding:
    source: str
    destination: str
    access: str


@dataclass(frozen=True, slots=True)
class _Policy:
    mounts: tuple[_Binding, ...]
    env: Mapping[str, str]
    network: bool

    def allowed_mounts(self, target_kind: str, worktree: str) -> tuple[_Binding, ...]:
        del target_kind, worktree
        return self.mounts

    def allowed_env(self, target_kind: str) -> Mapping[str, str]:
        del target_kind
        return self.env

    def allowed_network(self, target_kind: str) -> bool:
        del target_kind
        return self.network


class _Spy:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self) -> str:
        self.calls.append("started")
        return "started"


@dataclass(frozen=True, slots=True)
class _ProbePayload:
    mounts: list[tuple[str, str, bool, tuple[int, int]]]
    env: list[tuple[str, str]]
    network: tuple[int, int]
    cwd: str
    work: tuple[int, int]


@dataclass(frozen=True, slots=True)
class _GitState:
    head: bytes
    head_hash: str
    refs: str
    refs_hash: str
    index: bytes
    index_hash: str
    files: str
    files_hash: str


@dataclass(frozen=True, slots=True)
class _Runtime:
    backend: Path
    image: Path
    mounts: tuple[MountSpec, ...]
    programs: frozenset[str]
    digest: str

    def target(
        self,
        kind: Literal["agent", "analysis", "verifier"],
        worktree: Path,
        *,
        env: tuple[tuple[str, str], ...] = (),
    ) -> ExecutionTarget:
        return build_target(
            kind,
            worktree,
            runtime_mounts=self.mounts,
            allowed_programs=self.programs,
            profile_env=env,
        )

    def launcher(self) -> IsolatedLauncher:
        return IsolatedLauncher(self.backend)


class _WorktreeReport(Protocol):
    @property
    def head_before(self) -> str: ...

    @property
    def head_after(self) -> str: ...

    @property
    def head_preserved(self) -> bool: ...

    @property
    def refs_preserved(self) -> bool: ...

    @property
    def index_preserved(self) -> bool: ...

    @property
    def ordinary_refs_before(self) -> tuple[str, ...]: ...


class _CheckpointSnapshot(Protocol):
    @property
    def oid(self) -> str: ...

    @property
    def ref(self) -> str: ...

    @property
    def tree_oid(self) -> str: ...

    @property
    def index_hash_before(self) -> str: ...

    @property
    def index_hash_after(self) -> str: ...

    @property
    def worktree_report(self) -> _WorktreeReport: ...


@dataclass(slots=True)
class _Stand:
    root: Path
    repo: Path
    home: Path
    integration: Path
    base_oid: str
    source_oid: str
    target_oid: str
    sentinel: Path
    checkpoint: _CheckpointSnapshot | None = None


@dataclass(slots=True)
class _SessionLookup:
    rows: dict[tuple[str, str], WorkSession]

    def get(self, project_id: str, session_id: str) -> WorkSession | None:
        return self.rows.get((project_id, session_id))


@dataclass(slots=True)
class _PreviewStore:
    rows: dict[str, IntegrationPreview] = field(default_factory=dict)
    diffs: dict[str, str] = field(default_factory=dict)

    async def save(self, preview: IntegrationPreview, diff: str) -> None:
        self.rows[preview.preview_id] = preview
        self.diffs[preview.diff_ref] = diff

    async def load(
        self,
        project_id: str,
        session_id: str,
        preview_id: str,
    ) -> IntegrationPreview | None:
        row = self.rows.get(preview_id)
        if row is None or (row.project_id, row.session_id) != (project_id, session_id):
            return None
        return row


@dataclass(frozen=True, slots=True)
class _AuditRow:
    preview_id: str
    source_oid: str
    target_oid: str


@dataclass(slots=True)
class _IntegrationAudit:
    rows: list[_AuditRow] = field(default_factory=list)

    async def record_success(
        self,
        preview: IntegrationPreview,
        *,
        confirmed_source_oid: str,
        confirmed_target_oid: str,
        at_ms: int,
    ) -> str:
        del at_ms
        self.rows.append(
            _AuditRow(preview.preview_id, confirmed_source_oid, confirmed_target_oid)
        )
        return f"aud-{len(self.rows)}"


@final
class _SessionLocks:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.entries = 0

    @asynccontextmanager
    async def lock_writer(self, principal: object) -> AsyncGenerator[None]:
        del principal
        async with self._lock:
            self.entries += 1
            yield


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    session_id: str = _SESSION


@dataclass(frozen=True, slots=True)
class _Session:
    session_id: str


@final
class _BarrierStore:
    """Release both consumers into the conditional update together."""

    def __init__(self, inner: ConfirmTokenStore) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self._barrier: threading.Barrier | None = None
        self.consume_calls = 0

    def arm(self, barrier: threading.Barrier) -> None:
        self._barrier = barrier

    def disarm(self) -> None:
        self._barrier = None

    def load(self, token_id: str) -> StoredConfirmToken | None:
        return self._inner.load(token_id)

    def consume_once(
        self,
        token_id: str,
        action_digest: str,
        session_id: str,
        expires_at: int,
    ) -> int | None:
        with self._lock:
            self.consume_calls += 1
            barrier = self._barrier
        if barrier is not None:
            _ = barrier.wait(timeout=5)
        return self._inner.consume_once(
            token_id,
            action_digest,
            session_id,
            expires_at,
        )


@dataclass(slots=True)
class _Operation:
    operation_id: str
    status: str = "started"
    backup_ref: str | None = None
    failure: Failure | None = None


@dataclass(slots=True)
class _RestoreRepository:
    previews: dict[str, Preview] = field(default_factory=dict)
    operations: list[_Operation] = field(default_factory=list)

    def add(self, preview: Preview) -> None:
        self.previews[preview.preview_id] = preview

    async def get_for(self, actor: Actor, preview_id: str) -> Preview:
        del actor
        return self.previews[preview_id]

    async def begin(self, actor: Actor, preview: Preview, digest: str) -> str:
        del actor, preview, digest
        operation = _Operation(f"op-{len(self.operations) + 1}")
        self.operations.append(operation)
        return operation.operation_id

    async def attach_backup(self, operation_id: str, backup_ref: str) -> None:
        self._operation(operation_id).backup_ref = backup_ref

    async def finish(self, operation_id: str, *, failure: Failure | None) -> None:
        operation = self._operation(operation_id)
        operation.status = "succeeded" if failure is None else "failed"
        operation.failure = failure

    def _operation(self, operation_id: str) -> _Operation:
        for operation in self.operations:
            if operation.operation_id == operation_id:
                return operation
        raise AssertionError(operation_id)


@final
class _RestoreLocks:
    def __init__(self, adapter: CheckpointRestoreAdapter, *, writer_tab: str = _TAB) -> None:
        self._adapter = adapter
        self._writer_tab = writer_tab
        self._lock = asyncio.Lock()
        self.entries = 0

    @asynccontextmanager
    async def lock_writer(self, actor: Actor) -> AsyncGenerator[CheckpointRestoreAdapter]:
        if actor.tab_id != self._writer_tab:
            raise AconsoleError(
                code=ErrorCode.WORKTREE_BUSY,
                category=ErrorCategory.DOMAIN,
                message="Worktree writer lease is held by another tab",
            )
        async with self._lock:
            self.entries += 1
            yield self._adapter


class _FakeLauncher:
    """Substitute ChildLauncher that runs the admitted argv without bwrap."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, tuple[str, ...], tuple[tuple[str, str], ...]]] = []

    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        self.calls.append((target.kind, str(target.worktree), argv, target.env))
        local = (
            sys.executable,
            *(
                str(target.worktree / arg.removeprefix("/work/"))
                if arg.startswith("/work/")
                else arg
                for arg in argv[1:]
            ),
        )
        async with asyncio.timeout_at(deadline):
            return await asyncio.create_subprocess_exec(
                *local,
                cwd=target.worktree,
                env=dict(target.env),
                stdin=stdio.stdin,
                stdout=stdio.stdout,
                stderr=stdio.stderr,
                start_new_session=True,
            )


@pytest.mark.thread_unsafe
def test_g4_execution_gate(tmp_path: Path) -> None:
    """Run the ordered G4 stand and persist one candidate-bound report."""
    evidence_dir = Path(os.environ.get("G4_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    asyncio.run(_gate(tmp_path, evidence_dir))


@pytest.mark.thread_unsafe
def test_g4_substitute_launcher_check(tmp_path: Path) -> None:
    """Record the verifier flow with a substitute ChildLauncher."""
    asyncio.run(_substitute_launcher(tmp_path))


async def _gate(tmp_path: Path, evidence_dir: Path) -> None:
    runtime = _runtime(tmp_path)
    profile = _profile()
    candidate = _candidate(profile_digest(profile), runtime.digest)
    environment = _environment(runtime)
    stand = _stand(tmp_path)
    state_database = _state_database(tmp_path / "state.db")

    before = _git_state(stand)
    checks: dict[str, object] = {}

    checks["s02_environment"] = await _s02_environment(stand, runtime, tmp_path)
    checks["s03_trusted_git"] = await _s03_trusted_git(stand)
    checkpoint = _s04_shadow(stand, before)
    stand.checkpoint = checkpoint
    checks["s04_shadow_checkpoint"] = _checkpoint_evidence(checkpoint)
    checks["s07_stale_integration"] = await _s07_stale(stand, state_database)
    checks["s05_verified_oid"] = await _s05_verified_oid(
        stand,
        runtime,
        profile,
        tmp_path / "s05-scratch",
    )
    checks["s06_concurrent_consume"] = _s06_race(state_database)
    checks["s09_confirmed_restore"] = await _s09_restore(
        stand,
        checkpoint,
        state_database,
    )

    after = _git_state(stand)
    assert before.head == after.head
    assert before.head_hash == after.head_hash
    assert before.refs == after.refs
    assert before.refs_hash == after.refs_hash
    assert before.index == after.index
    assert before.index_hash == after.index_hash
    assert not stand.sentinel.exists()

    s05 = _check_mapping(checks, "s05_verified_oid")
    s06 = _check_mapping(checks, "s06_concurrent_consume")
    s07 = _check_mapping(checks, "s07_stale_integration")
    s09 = _check_mapping(checks, "s09_confirmed_restore")
    provenance: dict[str, object] = {
        "gate": "G4",
        "candidate": candidate,
        "environment": environment,
        "command": (
            "python -m pytest tests/acceptance/g4 "
            "tests/release/test_g4_execution.py -q"
        ),
        "order": list(_LANES),
        "stand": {
            "base_oid": stand.base_oid,
            "source_oid": stand.source_oid,
            "target_oid": stand.target_oid,
            "repo": str(stand.repo),
            "integration": str(stand.integration),
            "hook": str(stand.sentinel),
        },
        "checks": checks,
        "hashes": {
            "before": _state_evidence(before),
            "after": _state_evidence(after),
            "unchanged": {
                "head": before.head_hash == after.head_hash,
                "ordinary_refs": before.refs == after.refs,
                "index": before.index_hash == after.index_hash,
            },
        },
        "summary": {
            "checkpoint_oid": checkpoint.oid,
            "verified_oid": s05["verified_oid"],
            "stale_error": s07["error"],
            "consume_outcomes": s06["outcomes"],
            "restore_status": s09["status"],
            "sentinel_fired": False,
        },
    }
    target = evidence_dir / "g4_provenance.json"
    _write_json(target, provenance)
    assert target.is_file()


async def _substitute_launcher(tmp_path: Path) -> None:
    profile = _profile()
    stand = _stand(tmp_path)
    for relative, value in (
        (_STAGED, _STAGED_VALUE),
        (_UNSTAGED, _DIRTY),
    ):
        _ = (stand.repo / relative).write_text(value, encoding="utf-8")
    _ = _git(stand.repo, stand.home, "add", _STAGED)
    _ = (stand.repo / _MARKER).write_text(_DIRTY, encoding="utf-8")

    fake = _FakeLauncher()
    scratch = tmp_path / "fake-scratch"
    scratch.mkdir()
    seen: list[Path] = []

    def targets(checkout: Path) -> ExecutionTarget:
        seen.append(checkout)
        return build_target(
            "verifier",
            checkout,
            runtime_mounts=(),
            allowed_programs=frozenset({"/usr/bin/python3"}),
        )

    verifier = IndependentGateVerifier(
        stand.repo,
        targets=targets,
        runner=IsolatedVerifierProfileRunner(fake),
        scratch=scratch,
    )
    result = await asyncio.wait_for(
        verifier.verify(
            profile,
            checkout_oid=stand.base_oid,
            deadline=asyncio.get_running_loop().time() + _LIMIT,
        ),
        _LIMIT,
    )
    assert result.verified_oid == stand.base_oid
    assert result.verdict == "passed"
    assert result.exit_code == 0
    assert result.log == _COMMITTED
    assert len(fake.calls) == 1
    kind, worktree, argv, env = fake.calls[0]
    assert kind == "verifier"
    assert tuple(argv) == ("/usr/bin/python3", f"/work/{_GATE}")
    assert dict(env) == {
        "HOME": "/home/aconsole",
        "PATH": "/usr/bin",
        "LC_ALL": "C",
    }
    assert seen == [Path(worktree)]
    assert Path(worktree).resolve() != stand.repo
    assert not Path(worktree).exists()
    assert list(scratch.iterdir()) == []
    assert (stand.repo / _MARKER).read_text(encoding="utf-8") == _DIRTY

    evidence_dir = Path(os.environ.get("G4_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        evidence_dir / "g4_fake_launcher.json",
        {
            "gate": "G4",
            "check": "substitute_child_launcher",
            "candidate": _candidate(
                profile_digest(profile),
                _runtime_digest(Path("/usr/bin/bwrap"), ()),
            ),
            "requested_oid": stand.base_oid,
            "verified_oid": result.verified_oid,
            "verdict": result.verdict,
            "exit_code": result.exit_code,
            "log": result.log,
            "launcher_calls": len(fake.calls),
            "target_kind": kind,
            "target_worktree": worktree,
            "argv": list(argv),
            "env": list(env),
            "checkout_removed": not Path(worktree).exists(),
            "scratch_empty": list(scratch.iterdir()) == [],
            "dirty_worktree_preserved": True,
        },
    )


def _runtime(tmp_path: Path) -> _Runtime:
    host_usr = _host_usr()
    backend = _bwrap()
    image = tmp_path / "runtime-image"
    image.mkdir()
    helper = _APP / "src" / "infrastructure" / "runtime" / "isolated_helper.py"
    _ = (image / "isolated_helper.py").write_bytes(helper.read_bytes())
    mounts = [MountSpec(host_usr, "/usr", "ro")]
    for name in ("lib", "lib64"):
        source = host_usr / name
        if source.is_dir():
            mounts.append(MountSpec(source.resolve(), f"/{name}", "ro"))
    mounts.append(MountSpec(image, "/opt/aconsole", "ro"))
    frozen = tuple(mounts)
    digest = _runtime_digest(backend, frozen)
    return _Runtime(
        backend=backend,
        image=image,
        mounts=frozen,
        programs=frozenset({"/usr/bin/python3"}),
        digest=digest,
    )


def _runtime_digest(backend: Path, mounts: Sequence[MountSpec]) -> str:
    digest = hashlib.sha256()
    digest.update(b"aconsole.g4.runtime.v1\0")
    if backend.is_file():
        with backend.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    for mount in mounts:
        digest.update(os.fsencode(str(mount.source)))
        digest.update(b"\0")
        digest.update(mount.destination.encode())
        digest.update(b"\0")
        digest.update(mount.access.encode())
        digest.update(b"\0")
    helper = _APP / "src" / "infrastructure" / "runtime" / "isolated_helper.py"
    with helper.open("rb") as stream:
        digest.update(hashlib.file_digest(stream, "sha256").digest())
    host_usr = _host_usr()
    python = host_usr / "bin" / "python3"
    if python.is_file():
        digest.update(Path(os.path.realpath(python)).name.encode())
    return digest.hexdigest()


def _host_usr() -> Path:
    mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    destinations = tuple(Path(line.split()[4]) for line in mountinfo.splitlines())
    for candidate in (Path("/usr"), Path("/run/host/usr")):
        if not (candidate / "bin" / "python3").is_file():
            continue
        # Bubblewrap carries nested mounts into recursive binds.
        if not any(path != candidate and path.is_relative_to(candidate) for path in destinations):
            return candidate
    pytest.fail("no trusted /usr with /usr/bin/python3 and no nested mounts is available")


def _bwrap() -> Path:
    candidates = (Path("/usr/bin/bwrap"), Path("/run/host/usr/bin/bwrap"))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    found = shutil.which("bwrap")
    if found is not None:
        return Path(found)
    pytest.fail("bubblewrap is unavailable for the G4 execution gate")


def _profile() -> CiProfile:
    return CiProfile(
        version=1,
        fail_fast=True,
        stages=(
            CiStage(
                name="g4-gate",
                stack="python",
                argv=("/usr/bin/python3", f"/work/{_GATE}"),
                sandbox="bwrap_ro",
            ),
        ),
    )


def _candidate(profile_sha: str, runtime_sha: str) -> dict[str, object]:
    tree = _git_text(_REPO, "rev-parse", "HEAD^{tree}")
    head = _git_text(_REPO, "rev-parse", "HEAD")
    build = os.environ.get("G4_BUILD_ID") or os.environ.get("G4_TREE_ID") or tree
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": build,
        "cwd": str(_APP),
        "profile_digest": profile_sha,
        "runtime_digest": runtime_sha,
    }


def _environment(runtime: _Runtime) -> dict[str, object]:
    version = subprocess.run(
        [str(runtime.backend), "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    git = subprocess.run(
        ["/usr/bin/git", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "python": sys.version.split()[0],
        "python_full": sys.version.replace("\n", " "),
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "sqlite3": sqlite3.sqlite_version,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
        "platform": os.uname().release,
        "backend": str(runtime.backend),
        "backend_version": version.stdout.strip() or version.stderr.strip(),
        "backend_exit": version.returncode,
        "git": git.stdout.strip(),
        "git_exit": git.returncode,
    }


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _stand(tmp_path: Path) -> _Stand:
    home = tmp_path / "home"
    repo = (tmp_path / "repo").resolve()
    integration = (tmp_path / "integration").resolve()
    home.mkdir()
    repo.mkdir()
    _ = _git(repo, home, "init", "-b", "main")
    _ = _git(repo, home, "config", "core.autocrlf", "false")
    (repo / ".aconsole").mkdir()
    _ = (repo / _MARKER).write_text(_COMMITTED, encoding="utf-8")
    _ = (repo / _STAGED).write_text("staged-base\n", encoding="utf-8")
    _ = (repo / _UNSTAGED).write_text("dirty-base\n", encoding="utf-8")
    _ = (repo / _LOCK).write_text("lock-base\n", encoding="utf-8")
    _ = (repo / _GATE).write_text(_GATE_SOURCE, encoding="utf-8")
    _ = (repo / _PROBE).write_text(_PROBE_SOURCE, encoding="utf-8")
    _ = _git(repo, home, "add", "-A")
    _ = _git(repo, home, "commit", "-m", "base A")
    base = _git(repo, home, "rev-parse", "HEAD")

    _ = _git(repo, home, "switch", "-c", "target")
    _ = (repo / "target-only.txt").write_text("target\n", encoding="utf-8")
    _ = _git(repo, home, "add", "target-only.txt")
    _ = _git(repo, home, "commit", "-m", "target tree")
    target = _git(repo, home, "rev-parse", "HEAD")

    _ = _git(repo, home, "switch", "-c", "source")
    (repo / "src").mkdir()
    _ = (repo / "src" / "worker.py").write_text("worker = 1\n", encoding="utf-8")
    _ = _git(repo, home, "add", "src/worker.py")
    _ = _git(repo, home, "commit", "-m", "source tree")
    source = _git(repo, home, "rev-parse", "HEAD")
    _ = _git(repo, home, "switch", "main")
    _ = _git(repo, home, "worktree", "add", str(integration), "source")

    sentinel = repo / ".git" / _SENTINEL
    hook = repo / ".git" / "hooks" / _HOOK
    _ = hook.write_text(
        f"#!/bin/sh\nprintf '%s\\n' fired >> {_quote(str(sentinel))}\n",
        encoding="utf-8",
    )
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR)

    _ = _git_hooked(repo, home, "update-ref", "refs/heads/hook-probe", base)
    assert sentinel.is_file()
    _ = _git(repo, home, "update-ref", "-d", "refs/heads/hook-probe")
    sentinel.unlink()

    _ = (repo / _STAGED).write_text(_STAGED_VALUE, encoding="utf-8")
    _ = _git(repo, home, "add", _STAGED)
    _ = (repo / _UNSTAGED).write_text(_DIRTY, encoding="utf-8")
    _ = (repo / _LOCK).write_text("lock-B\n", encoding="utf-8")
    return _Stand(repo, repo, home, integration, base, source, target, sentinel)


async def _s02_environment(
    stand: _Stand,
    runtime: _Runtime,
    tmp_path: Path,
) -> dict[str, object]:
    target = runtime.target("analysis", stand.repo)
    launcher = runtime.launcher()
    process = await asyncio.wait_for(
        launcher.launch(
            target,
            ("/usr/bin/python3", f"/work/{_PROBE}"),
            stdio=ChildStdio(
                asyncio.subprocess.DEVNULL,
                asyncio.subprocess.PIPE,
                asyncio.subprocess.PIPE,
            ),
            deadline=asyncio.get_running_loop().time() + _LIMIT,
        ),
        _LIMIT,
    )
    result = await asyncio.wait_for(
        collect_process(
            process,
            deadline=asyncio.get_running_loop().time() + _LIMIT,
            cap=65536,
        ),
        _LIMIT,
    )
    assert result.exit_code == 0, result.stderr.decode()
    payload = msgspec.json.decode(result.stdout, type=_ProbePayload)
    mounts = payload.mounts
    env = dict(payload.env)
    network = payload.network
    work = payload.work
    work_info = os.stat(stand.repo)
    parent_network = os.stat("/proc/self/ns/net")

    assert payload.cwd == "/work"
    assert env == dict(target.env)
    assert work == (work_info.st_dev, work_info.st_ino)
    assert network != (parent_network.st_dev, parent_network.st_ino)
    by_destination = {destination: (fs, ro, identity) for destination, fs, ro, identity in mounts}
    assert by_destination["/work"] == ("btrfs", True, work)
    assert by_destination["/home/aconsole"][0] == "tmpfs"
    assert "/tmp" in by_destination
    assert "/proc" in by_destination
    assert all(
        destination == "/"
        or destination == "/work"
        or destination.startswith(("/dev", "/proc", "/tmp", "/home/aconsole", "/control"))
        or destination in {"/usr", "/lib", "/lib64", "/opt/aconsole"}
        for destination, _, _, _ in mounts
    )
    assert all(
        not destination.startswith(str(tmp_path / _ARTIFICIAL_HOME))
        for destination, _, _, _ in mounts
    )

    artificial_home = tmp_path / _ARTIFICIAL_HOME
    artificial_home.mkdir()
    secret = artificial_home / "secret.txt"
    _ = secret.write_text("outside\n", encoding="utf-8")
    policy = _Policy(
        tuple(
            _Binding(str(mount.source), mount.destination, mount.access)
            for mount in target.bind_mounts
        ),
        dict(target.env),
        True,
    )
    inspector = FailClosedInspector()
    spy = _Spy()
    matching = matching_environment(
        policy,
        target_kind="analysis",
        worktree=str(stand.repo),
    )
    assert (
        inspector.start(
            policy,
            matching,
            spy,
            target_kind="analysis",
            worktree=str(stand.repo),
        )
        == "started"
    )
    undeclared = undeclared_home_environment(
        policy,
        target_kind="analysis",
        worktree=str(stand.repo),
        artificial_home=str(artificial_home),
    )
    with pytest.raises(AconsoleError) as caught:
        _ = inspector.start(
            policy,
            undeclared,
            spy,
            target_kind="analysis",
            worktree=str(stand.repo),
        )
    assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert caught.value.category == ErrorCategory.SECURITY
    assert str(artificial_home) in caught.value.message
    assert spy.calls == ["started"]
    assert secret.read_text(encoding="utf-8") == "outside\n"
    return {
        "declared_mounts": [
            {
                "source": str(mount.source),
                "destination": mount.destination,
                "access": mount.access,
            }
            for mount in target.bind_mounts
        ],
        "mounts": [
            {
                "destination": destination,
                "filesystem": fs,
                "read_only": ro,
                "identity": list(identity),
            }
            for destination, fs, ro, identity in mounts
        ],
        "env": env,
        "cwd": payload.cwd,
        "network_namespace": list(network),
        "parent_network_namespace": [parent_network.st_dev, parent_network.st_ino],
        "work_identity": list(work),
        "policy_launches": len(spy.calls),
        "extra_home_rejected": True,
        "extra_home_read": False,
    }


async def _s03_trusted_git(stand: _Stand) -> dict[str, object]:
    runner = TrustedGitRunner(stand.repo)
    resolved = await runner.resolve_commit("HEAD")
    assert resolved == stand.base_oid
    kind = await runner.run("cat-file", ("-t", stand.base_oid))
    assert kind.returncode == 0
    assert kind.text.strip() == "commit"
    with pytest.raises(AconsoleError) as caught:
        _ = await runner.execute("rev-parse", ("--git-dir=/tmp/g4-outside",))
    assert caught.value.code == ErrorCode.GIT_COMMAND_FAILED
    assert caught.value.category == ErrorCategory.INFRA
    with pytest.raises(AconsoleError) as subcommand:
        _ = await runner.execute("config", ("--list",))
    assert subcommand.value.code == ErrorCode.GIT_COMMAND_FAILED
    assert not stand.sentinel.exists()
    return {
        "resolved_oid": resolved,
        "cat_file_type": kind.text.strip(),
        "forbidden_argument_error": caught.value.code.value,
        "forbidden_subcommand_error": subcommand.value.code.value,
        "hook_sentinel": str(stand.sentinel),
        "hook_fired": stand.sentinel.exists(),
    }


def _s04_shadow(stand: _Stand, before: _GitState) -> _CheckpointSnapshot:
    snapshot = CheckpointEngine().create_shadow_checkpoint(
        stand.repo,
        ref=_CHECKPOINT_REF,
    )
    assert snapshot.index_hash_before == before.index_hash
    assert snapshot.index_hash_after == before.index_hash
    report = snapshot.worktree_report
    assert report.head_preserved is True
    assert report.refs_preserved is True
    assert report.index_preserved is True
    assert _git(stand.repo, stand.home, "rev-parse", _CHECKPOINT_REF) == snapshot.oid
    assert _git(stand.repo, stand.home, "cat-file", "-t", snapshot.oid) == "commit"
    assert _show(stand, snapshot.oid, _STAGED) == _CHECKPOINT_STAGED
    assert _show(stand, snapshot.oid, _UNSTAGED) == _CHECKPOINT_DIRTY
    tree = _git(stand.repo, stand.home, "ls-tree", "-r", "--name-only", snapshot.oid)
    assert _LOCK not in tree.splitlines()
    assert _git_state(stand) == before
    return snapshot


def _checkpoint_evidence(snapshot: _CheckpointSnapshot) -> dict[str, object]:
    report = snapshot.worktree_report
    return {
        "oid": snapshot.oid,
        "ref": snapshot.ref,
        "tree_oid": snapshot.tree_oid,
        "index_hash_before": snapshot.index_hash_before,
        "index_hash_after": snapshot.index_hash_after,
        "head_before": report.head_before,
        "head_after": report.head_after,
        "head_preserved": report.head_preserved,
        "refs_preserved": report.refs_preserved,
        "index_preserved": report.index_preserved,
        "ordinary_refs": list(report.ordinary_refs_before),
        "staged": _CHECKPOINT_STAGED,
        "unstaged": _CHECKPOINT_DIRTY,
        "service_lock_present": False,
    }


async def _s07_stale(
    stand: _Stand,
    database: Path,
) -> dict[str, object]:
    clock = _Clock()
    session = WorkSession(
        session_id=_SESSION,
        project_id=_PROJECT,
        title="G4 integration",
        worktree_path=str(stand.integration),
        status=SessionStatus.ACTIVE,
        writer_tab_id=_TAB,
    )
    sessions = _SessionLookup({(_PROJECT, _SESSION): session})
    store = _PreviewStore()
    preview = await asyncio.wait_for(
        PreviewIntegration(
            sessions,
            store,
            IntegrationPreviewReader(),
            clock=clock,
        ).preview(_Principal(), _SESSION, _TARGET_REF),
        _LIMIT,
    )
    assert preview.source_oid == stand.source_oid
    assert preview.target_oid == stand.target_oid

    tokens = ConfirmTokenStore(database, clock)
    tokens.record(
        _INTEGRATION_TOKEN,
        _SESSION,
        integration_digest(preview),
        preview.expires_at_ms,
    )
    audit = _IntegrationAudit()
    locks = _SessionLocks()
    use_case = IntegrateSession(
        sessions,
        store,
        IntegrationSessionWriter(),
        locks,
        audit,
        ConsumeConfirmToken(tokens, clock),
        clock,
    )
    target_before = _git(stand.repo, stand.home, "rev-parse", _TARGET_REF)
    _ = (stand.integration / "src" / "worker.py").write_text(
        "worker = 2\n",
        encoding="utf-8",
    )
    _ = _git(stand.integration, stand.home, "add", "src/worker.py")
    _ = _git(stand.integration, stand.home, "commit", "-m", "source moved")
    moved = _git(stand.integration, stand.home, "rev-parse", "HEAD")
    assert moved != stand.source_oid
    target_mid = _git(stand.repo, stand.home, "rev-parse", _TARGET_REF)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            use_case.integrate(_Principal(), preview.preview_id, _INTEGRATION_TOKEN),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.DOMAIN
    token = tokens.load(_INTEGRATION_TOKEN)
    assert token is not None and token.consumed_at is None
    assert audit.rows == []
    assert locks.entries == 1
    target_after = _git(stand.repo, stand.home, "rev-parse", _TARGET_REF)
    assert target_before == target_mid == target_after == stand.target_oid

    _ = _git(stand.integration, stand.home, "reset", "--hard", stand.source_oid)
    assert _git(stand.integration, stand.home, "rev-parse", "HEAD") == stand.source_oid
    assert _git(stand.repo, stand.home, "rev-parse", "source") == stand.source_oid
    return {
        "preview_id": preview.preview_id,
        "source_oid": preview.source_oid,
        "target_oid": preview.target_oid,
        "moved_source_oid": moved,
        "error": caught.value.code.value,
        "category": caught.value.category.value,
        "target_ref_before": target_before,
        "target_ref_after": target_after,
        "audit_rows": len(audit.rows),
        "token_consumed": token.consumed_at is not None,
        "writer_locks": locks.entries,
    }


async def _s05_verified_oid(
    stand: _Stand,
    runtime: _Runtime,
    profile: CiProfile,
    scratch: Path,
) -> dict[str, object]:
    scratch.mkdir()
    marker = stand.repo / _MARKER
    _ = marker.write_text(_DIRTY, encoding="utf-8")
    before = _git_state(stand)
    seen: list[Path] = []

    def targets(checkout: Path) -> ExecutionTarget:
        seen.append(checkout)
        return runtime.target("verifier", checkout)

    verifier = IndependentGateVerifier(
        stand.repo,
        targets=targets,
        runner=IsolatedVerifierProfileRunner(runtime.launcher()),
        scratch=scratch,
    )
    result: GateRunResult = await asyncio.wait_for(
        verifier.verify(
            profile,
            checkout_oid=stand.base_oid,
            deadline=asyncio.get_running_loop().time() + _LIMIT,
        ),
        _LIMIT,
    )
    assert result.requested_oid == stand.base_oid
    assert result.verified_oid == stand.base_oid
    assert result.verdict == "passed"
    assert result.exit_code == 0
    assert result.log == _COMMITTED
    assert _DIRTY not in result.log
    assert len(seen) == 1
    checkout = seen[0]
    assert checkout.resolve() != stand.repo
    assert stand.repo not in checkout.resolve().parents
    assert not checkout.exists()
    assert list(scratch.iterdir()) == []
    after = _git_state(stand)
    assert after.head == before.head
    assert after.refs == before.refs
    assert after.index == before.index
    assert marker.read_text(encoding="utf-8") == _DIRTY
    return {
        "requested_oid": result.requested_oid,
        "verified_oid": result.verified_oid,
        "verdict": result.verdict,
        "exit_code": result.exit_code,
        "log": result.log,
        "checkout": str(checkout),
        "checkout_removed": not checkout.exists(),
        "scratch_empty": list(scratch.iterdir()) == [],
        "dirty_worktree_preserved": marker.read_text(encoding="utf-8") == _DIRTY,
        "profile_digest": profile_digest(profile),
    }


def _s06_race(database: Path) -> dict[str, object]:
    clock = _Clock()
    store = ConfirmTokenStore(database, clock)
    store.record(_RACE_TOKEN, _SESSION, _RACE_DIGEST, _NOW + _TTL)
    gate = _BarrierStore(store)
    use_case = ConsumeConfirmToken(gate, clock)
    barrier = threading.Barrier(2)
    gate.arm(barrier)
    results: list[ConsumedConfirmation | BaseException] = []
    lock = threading.Lock()

    def run() -> None:
        try:
            outcome: ConsumedConfirmation | BaseException = use_case.execute(
                _Session(_SESSION),
                _RACE_TOKEN,
                _RACE_DIGEST,
            )
        except BaseException as exc:
            outcome = exc
        with lock:
            results.append(outcome)

    threads = [
        threading.Thread(target=run, name="g4-consume-a"),
        threading.Thread(target=run, name="g4-consume-b"),
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        if any(thread.is_alive() for thread in threads) and not barrier.broken:
            barrier.abort()
            for thread in threads:
                thread.join(timeout=5)
    finally:
        gate.disarm()
    assert not [thread.name for thread in threads if thread.is_alive()]

    accepted = [item for item in results if isinstance(item, ConsumedConfirmation)]
    refused = [item for item in results if isinstance(item, AconsoleError)]
    assert len(results) == 2
    assert len(accepted) == 1
    assert len(refused) == 1
    assert refused[0].code == ErrorCode.CONFIRM_TOKEN_INVALID
    assert refused[0].category == ErrorCategory.SECURITY
    assert refused[0].details["reason"] == "reused"
    assert gate.consume_calls == 2
    row = _token_row(database, _RACE_TOKEN)
    assert row.consumed_at == _NOW
    outcomes: list[str] = []
    for item in results:
        if isinstance(item, ConsumedConfirmation):
            outcomes.append("consumed")
        elif isinstance(item, AconsoleError):
            outcomes.append(str(item.details["reason"]))
        else:
            outcomes.append(type(item).__name__)
    return {
        "token": _RACE_TOKEN,
        "outcomes": outcomes,
        "consume_calls": gate.consume_calls,
        "accepted": len(accepted),
        "refused": refused[0].details["reason"],
        "consumed_at": row.consumed_at,
        "carrier": "state.db confirm_tokens",
    }


async def _s09_restore(
    stand: _Stand,
    checkpoint: _CheckpointSnapshot,
    database: Path,
) -> dict[str, object]:
    adapter = CheckpointRestoreAdapter(stand.repo)
    stamp = adapter.stamp()
    clock = _Clock()
    preview = Preview(
        preview_id="preview-g4-restore",
        project_id=_PROJECT,
        session_id=_SESSION,
        checkpoint_id="checkpoint-A",
        checkpoint_ref=checkpoint.ref,
        checkpoint_oid=checkpoint.oid,
        expected=stamp,
        expires_at_ms=_NOW + _TTL,
    )
    tokens = ConfirmTokenStore(database, clock)
    tokens.record(
        _RESTORE_TOKEN,
        _SESSION,
        restore_digest(preview),
        preview.expires_at_ms,
    )
    repository = _RestoreRepository()
    repository.add(preview)
    locks = _RestoreLocks(adapter)
    use_case = RestoreCheckpoint(
        repository,
        locks,
        ConsumeConfirmToken(tokens, clock),
        clock,
    )
    actor = Actor(_PROJECT, _SESSION, _TAB)
    result: RestoreResult = await asyncio.wait_for(
        use_case.execute(actor, preview.preview_id, _RESTORE_TOKEN),
        _LIMIT,
    )
    assert result.status == "succeeded"
    assert result.reason is None
    assert result.backup_ref is not None
    assert _git(stand.repo, stand.home, "rev-parse", result.backup_ref)
    assert len(repository.operations) == 1
    operation = repository.operations[0]
    assert operation.status == "succeeded"
    assert operation.backup_ref == result.backup_ref
    assert operation.failure is None
    assert (stand.repo / _MARKER).read_text(encoding="utf-8") == _COMMITTED
    assert (stand.repo / _STAGED).read_text(encoding="utf-8") == _CHECKPOINT_STAGED
    assert (stand.repo / _UNSTAGED).read_text(encoding="utf-8") == _CHECKPOINT_DIRTY
    assert (stand.repo / _LOCK).read_text(encoding="utf-8") == "lock-B\n"
    token = _token_row(database, _RESTORE_TOKEN)
    assert token.consumed_at == _NOW

    before_repeat = _git_state(stand)
    with pytest.raises(AconsoleError) as replay:
        _ = ConsumeConfirmToken(tokens, clock).execute(
            _Session(_SESSION),
            _RESTORE_TOKEN,
            restore_digest(preview),
        )
    assert replay.value.code == ErrorCode.CONFIRM_TOKEN_INVALID
    assert replay.value.details["reason"] == "reused"
    with pytest.raises(AconsoleError) as stale:
        _ = await asyncio.wait_for(
            use_case.execute(actor, preview.preview_id, _RESTORE_TOKEN),
            _LIMIT,
        )
    assert stale.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert len(repository.operations) == 1
    assert _git_state(stand) == before_repeat
    return {
        "preview_id": preview.preview_id,
        "checkpoint_oid": preview.checkpoint_oid,
        "status": result.status,
        "operation_id": result.operation_id,
        "backup_ref": result.backup_ref,
        "audit_rows": len(repository.operations),
        "head": before_repeat.head_hash,
        "index": before_repeat.index_hash,
        "restored_marker": _COMMITTED.strip(),
        "restored_staged": _CHECKPOINT_STAGED.strip(),
        "restored_unstaged": _CHECKPOINT_DIRTY.strip(),
        "service_lock_excluded": True,
        "repeat_token_error": replay.value.code.value,
        "repeat_reason": replay.value.details["reason"],
        "stale_preview_error": stale.value.code.value,
        "writer_locks": locks.entries,
    }


def _state_database(path: Path) -> Path:
    upgrade(path, "0004")
    connection = sqlite3.connect(path, timeout=5)
    try:
        _ = connection.execute("PRAGMA foreign_keys = ON")
        for session_id, project_id, worktree, now in _SESSION_ROWS:
            _ = connection.execute(
                _INSERT_SESSION,
                (session_id, project_id, session_id, worktree, now, now),
            )
        connection.commit()
    finally:
        connection.close()
    return path


def _token_row(path: Path, token_id: str) -> StoredConfirmToken:
    connection = sqlite3.connect(path, timeout=5)
    try:
        _ = connection.execute("PRAGMA query_only = ON")
        cursor = connection.execute(_READ_TOKEN, (token_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    finally:
        connection.close()
    if not _is_row(raw) or len(raw) != 5:
        raise AssertionError(raw)
    stored_token_id, session_id, digest, expires_at, consumed_at = raw
    assert isinstance(stored_token_id, str)
    assert isinstance(session_id, str)
    assert isinstance(digest, str)
    assert isinstance(expires_at, int)
    assert consumed_at is None or isinstance(consumed_at, int)
    return StoredConfirmToken(stored_token_id, session_id, digest, expires_at, consumed_at)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _git_state(stand: _Stand) -> _GitState:
    head = (stand.repo / ".git" / "HEAD").read_bytes()
    refs = _git(
        stand.repo,
        stand.home,
        "for-each-ref",
        "--format=%(refname) %(objectname)",
    )
    ordinary = "\n".join(
        line for line in refs.splitlines() if not line.startswith("refs/aconsole/")
    )
    index = (stand.repo / ".git" / "index").read_bytes()
    files = "\n".join(
        f"{path}\0{digest}"
        for path, digest in sorted(_worktree_hashes(stand.repo).items())
    )
    return _GitState(
        head=head,
        head_hash=_sha(head),
        refs=ordinary,
        refs_hash=_sha(ordinary.encode()),
        index=index,
        index_hash=_sha(index),
        files=files,
        files_hash=_sha(files.encode()),
    )


def _state_evidence(state: _GitState) -> dict[str, object]:
    return {
        "head": state.head_hash,
        "ordinary_refs": state.refs_hash,
        "index": state.index_hash,
        "worktree": state.files_hash,
        "refs": state.refs.splitlines(),
    }


def _worktree_hashes(root: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for directory, _, files in os.walk(root, followlinks=False):
        current = Path(directory)
        for name in files:
            path = current / name
            relative = path.relative_to(root).as_posix()
            if relative == ".git" or relative.startswith(".git/"):
                continue
            found[relative] = _sha(path.read_bytes())
    return found


def _git_text(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr.strip() or completed.stdout.strip())
    return completed.stdout.strip()


def _git(repo: Path, home: Path, *args: str) -> str:
    return _git_raw(repo, home, "-c", "core.hooksPath=/dev/null", *args)


def _git_hooked(repo: Path, home: Path, *args: str) -> str:
    return _git_raw(repo, home, *args)


def _git_raw(repo: Path, home: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_env(home),
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _show(stand: _Stand, oid: str, path: str) -> str:
    completed = subprocess.run(
        ["git", "show", f"{oid}:{path}"],
        cwd=stand.repo,
        env=_env(stand.home),
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def _env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "AConsole",
        "GIT_AUTHOR_EMAIL": "aconsole@localhost",
        "GIT_COMMITTER_NAME": "AConsole",
        "GIT_COMMITTER_EMAIL": "aconsole@localhost",
    }


def _quote(path: str) -> str:
    return "'" + path.replace("'", "'\"'\"'") + "'"


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _check_mapping(checks: Mapping[str, object], name: str) -> Mapping[str, object]:
    value = checks[name]
    assert isinstance(value, Mapping)
    return cast("Mapping[str, object]", value)


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    _ = path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    _ = pytest.main([__file__, "-q"])
