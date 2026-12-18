"""G10 release smoke: one candidate wheel, bundle, browser, and journey.

The gate starts from the artifacts produced by ``scripts/build.sh``. A wheel is
installed into a fresh environment from a working directory outside the
checkout, the built presentation bundle is served by the installed package, and
Playwright opens the installed bundle with a real WebSocket gateway. The same
candidate then runs the project -> session -> PTY/Stream -> approval ->
freeze/claim/L2 -> Gate Blast -> checkpoint diff -> reconnect -> stop route
through the public use cases and a real state database.

Evidence is written to ``G10_EVIDENCE_DIR/g10_provenance.json`` when that
variable is set, otherwise under ``tmp_path``. The gate command is::

    bash scripts/ci.sh
    bash scripts/build.sh
    env PYTHON_GIL=1 python -m pytest tests/acceptance tests/release -q
    cd src/presentation/client
    npm run test
    npm run test:e2e
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import time
import venv
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import msgspec
import pytest

from application.interfaces.outbound.ci_profile_runner_protocol import (
    VerifiedCiProfile,
)
from application.use_cases.claim_node import ClaimNode
from application.use_cases.create_session import CreateSession
from application.use_cases.draft_graph_dto import (
    DraftGraph,
    DraftNode,
    DraftReceipt,
)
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
from application.use_cases.freeze_plan import FreezePlan
from application.use_cases.poll_gate_job import PollGateJob
from application.use_cases.resolve_approval import ApprovalPending, ResolveApproval
from application.use_cases.save_draft_plan import SaveDraftPlan
from application.use_cases.submit_node_step import SubmitNodeStep
from application.use_cases.submit_node_step_dto import StepSubmission
from bootstrap.app_config import AppConfig
from bootstrap.loopback_gateway import LoopbackGateway
from contracts.snapshot_dto import (
    AppSnapshot,
    SessionSnapshot,
    SnapshotEnvelope,
)
from domain.entities.freeze_contract_item import FreezeContractItem
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from domain.enums.domain_enums import (
    ActorRole,
    ApprovalDecision,
    ApprovalStatus,
    AttemptStatus,
    L2StepCursor,
    NodeStatus,
    TopologyPhase,
)
from domain.policies.gate_profile_spec import GateProfileSpec
from infrastructure.git.checkpoint_engine import CheckpointEngine
from infrastructure.git.scoped_diff_reader import ScopedDiffReader
from infrastructure.persistence.approval_repository import ApprovalRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.plan_draft_uow import SqlitePlanDraftUnitOfWork
from infrastructure.persistence.plan_repository import save_plan
from infrastructure.persistence.plan_uow import SqlitePlanUnitOfWork
from infrastructure.persistence.project_connection import (
    open_project_writer,
)
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.worktree_preparer import DirectoryWorktreePreparer
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import WsGateway

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_PACK = _APP / "pack"
_CLIENT = _APP / "src" / "presentation" / "client"
_VERSION = "0.2.23"
_WHEEL = f"aconsole-{_VERSION}-py3-none-any.whl"
_PACKAGES = (
    "application",
    "bootstrap",
    "contracts",
    "core",
    "domain",
    "infrastructure",
    "presentation",
)
_REFERENCE = re.compile(r'(?:src|href)="(/[^"]+)"')
_PROJECT = "prj_g10_smoke"
_PLAN = "pln_g10_smoke"
_REQUEST = "req_g10_smoke"
_ACTOR = "actor_g10_smoke"
_TAB = "tab_g10_smoke"
_BOOT = "boot_g10_smoke"
_SESSION = "ses_g10_smoke"
_PTY_MARKER = b"ACONSOLE_G10_PTY"
_STREAM_MARKER = "Привет"
_NOW_MS = 1_700_000_000_000
_GATE = GateProfileSpec(
    format_argv=("ruff", "format"),
    fix_argv=("ruff", "check", "--fix"),
    lint_argv=("ruff", "check"),
    types_argv=("basedpyright",),
    tests_argv=("pytest",),
).as_mapping()
_TIMEOUT = 20.0


class _WheelArtifact(msgspec.Struct):
    file: str
    sha256: str


class _BundleArtifact(msgspec.Struct):
    directory: str
    sha256: str
    files: dict[str, str]


class _BuildMetadata(msgspec.Struct):
    build_id: str
    version: str
    wheel: _WheelArtifact
    presentation: _BundleArtifact


class _BundleMetadata(msgspec.Struct):
    build_id: str
    version: str


class _Health(msgspec.Struct):
    status: str
    ready: bool


class _Response(msgspec.Struct):
    status: int
    headers: dict[str, str]
    body: bytes


class _Probe(msgspec.Struct):
    version: str
    packages: dict[str, str]


class _BrowserResult(msgspec.Struct):
    connection: str
    sessions: int
    panels: list[str]
    errors: list[str]
    build_id: str


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    actor_id: str = _ACTOR
    project_ids: frozenset[str] = frozenset({_PROJECT})


@dataclass(frozen=True, slots=True)
class _TabPrincipal:
    project_id: str = _PROJECT
    tab_id: str = _TAB
    boot_id: str | None = _BOOT
    actor: ActorRole = ActorRole.HUMAN


@dataclass(frozen=True, slots=True)
class _Root:
    root_path: str


class _Roots:
    def __init__(self, root: Path) -> None:
        self._root: Path = root

    def find(self, access: object, project_id: str) -> _Root:
        del access
        assert project_id == _PROJECT
        return _Root(str(self._root))


class _Profiles:
    def ensure_allowed(self, profile_id: str) -> None:
        assert profile_id == "smoke"


@dataclass(slots=True)
class _GateStore:
    """Atomic in-memory Gate Blast writer used by the release smoke route."""

    project_id: str = _PROJECT
    jobs: dict[str, GateJobRef] = field(default_factory=dict)
    receipts: dict[GateCacheKey, GateReceipt] = field(default_factory=dict)
    active: dict[GateCacheKey, str] = field(default_factory=dict)
    _lock: asyncio.Lock = field(
        default_factory=asyncio.Lock,
        init=False,
        repr=False,
        compare=False,
    )

    def find_receipt(self, key: GateCacheKey) -> GateReceipt | None:
        return self.receipts.get(key)

    async def reserve(self, request: GateBlastRequest) -> GateJobRef:
        async with self._lock:
            receipt = self.find_receipt(request.key)
            if receipt is not None:
                return self.jobs[receipt.job_id]
            active = self.active.get(request.key)
            if active is not None:
                return self.jobs[active]
            job_id = f"job_{len(self.jobs) + 1}"
            ref = GateJobRef(
                job_id=job_id,
                project_id=request.project_id,
                target_oid=request.target_oid,
                key=request.key,
                status="running",
                created=True,
            )
            self.jobs[job_id] = ref
            self.active[request.key] = job_id
            return ref

    async def finalize(
        self,
        job_id: str,
        result: GateVerificationResult,
        *,
        receipt: GateReceipt | None,
    ) -> GateJobRef:
        async with self._lock:
            current = self.jobs[job_id]
            status: GateStatus = (
                "passed"
                if receipt is not None
                else "timeout"
                if result.verdict == "timeout"
                else "failed"
            )
            updated = GateJobRef(
                job_id=current.job_id,
                project_id=current.project_id,
                target_oid=current.target_oid,
                key=current.key,
                status=status,
                receipt=receipt,
                verified_oid=result.verified_oid,
                exit_code=result.exit_code,
            )
            self.jobs[job_id] = updated
            if receipt is not None:
                self.receipts[current.key] = receipt
            _ = self.active.pop(current.key, None)
            return updated

    def find_scoped(self, project_id: str, job_id: str) -> GateJobRef | None:
        if project_id != self.project_id:
            return None
        return self.jobs.get(job_id)


@dataclass(frozen=True, slots=True)
class _Verification:
    requested_oid: str
    verified_oid: str | None
    verdict: GateVerdict
    exit_code: int
    log: str = ""


class _Verifier:
    def __init__(self, repo: Path) -> None:
        self._repo: Path = repo
        self.calls: int = 0

    async def verify(
        self,
        profile: VerifiedCiProfile,
        *,
        checkout_oid: str,
        deadline: float,
    ) -> _Verification:
        del profile
        self.calls += 1
        async with asyncio.timeout_at(deadline):
            process = await asyncio.create_subprocess_exec(
                "git",
                "-C",
                str(self._repo),
                "cat-file",
                "-e",
                f"{checkout_oid}^{{commit}}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _stdout, stderr = await process.communicate()
        passed = process.returncode == 0
        return _Verification(
            requested_oid=checkout_oid,
            verified_oid=checkout_oid if passed else None,
            verdict="passed" if passed else "failed",
            exit_code=0 if passed else 1,
            log=stderr.decode("utf-8", "replace"),
        )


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


class _ApprovalWriter:
    def __init__(self, repository: ApprovalRepository, writer: SqliteWriterThread) -> None:
        self._repository: ApprovalRepository = repository
        self._writer: SqliteWriterThread = writer

    async def decide(
        self,
        session_id: str,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        now_ms: int,
    ) -> object:
        return await self._repository.decide_async(
            self._writer,
            session_id,
            approval_id,
            nonce,
            decision,
            now_ms,
        )


class _Publisher:
    def __init__(self) -> None:
        self.results: list[object] = []

    async def approval_resolved(self, result: object) -> None:
        self.results.append(result)


@pytest.mark.thread_unsafe
def test_g10_release_smoke(tmp_path: Path) -> None:
    """Run the installed candidate and the complete release user route."""
    evidence_dir = Path(os.environ.get("G10_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    metadata = _read_metadata()
    _assert_artifacts(metadata)

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    wheel = _PACK / metadata.wheel.file
    runtime_env = _install_candidate(runtime, wheel)
    installed = _probe_installed(runtime_env, metadata)
    daemon = _installed_daemon(runtime, runtime_env, metadata)
    browser = _installed_browser(runtime, runtime_env, metadata)
    journey = asyncio.run(_journey(tmp_path / "journey"))

    evidence: dict[str, object] = {
        "gate": "G10",
        "candidate": _candidate(metadata),
        "environment": _environment(),
        "artifacts": {
            "version": metadata.version,
            "build_id": metadata.build_id,
            "wheel": metadata.wheel.file,
            "wheel_sha256": metadata.wheel.sha256,
            "presentation_sha256": metadata.presentation.sha256,
            "sha256sums": str(_PACK / "SHA256SUMS"),
        },
        "installed": installed,
        "daemon": daemon,
        "browser": browser,
        "journey": journey,
    }
    _write_json(evidence_dir / "g10_provenance.json", evidence)
    _assert_evidence(evidence)


def _read_metadata() -> _BuildMetadata:
    metadata = msgspec.json.decode(
        (_PACK / "build.json").read_bytes(),
        type=_BuildMetadata,
    )
    assert metadata.version == _VERSION
    assert re.fullmatch(r"[0-9a-f]{64}", metadata.build_id)
    assert metadata.wheel.file == _WHEEL
    assert (metadata.wheel.sha256) == _sha256(_PACK / _WHEEL)
    bundle = _PACK / metadata.presentation.directory
    digest, hashes = _bundle_digest(bundle)
    assert metadata.presentation.sha256 == digest
    assert metadata.presentation.files == hashes
    assert (_PACK / "BUILD_ID").read_text(encoding="utf-8").strip() == metadata.build_id
    assert (bundle / "BUILD_ID").read_text(encoding="utf-8").strip() == metadata.build_id
    bundle_metadata = msgspec.json.decode(
        (bundle / "build.json").read_bytes(),
        type=_BundleMetadata,
    )
    assert bundle_metadata.build_id == metadata.build_id
    assert bundle_metadata.version == _VERSION
    return metadata


def _assert_artifacts(metadata: _BuildMetadata) -> None:
    sums = _read_sums(_PACK / "SHA256SUMS")
    bundle = _PACK / metadata.presentation.directory
    assert (bundle / "index.html").is_file()
    assert any(name.endswith(".js") for name in sums)
    assert any(name.endswith(".css") for name in sums)
    for name, digest in sums.items():
        assert not name.startswith("/") and ".." not in name.split("/")
        path = _APP / name
        assert path.is_file(), name
        assert _sha256(path) == digest, name
    _assert_wheel(_PACK / metadata.wheel.file)


def _assert_wheel(wheel: Path) -> None:
    dist_info = f"aconsole-{_VERSION}.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for package in _PACKAGES:
            assert f"{package}/__init__.py" in names, package
        assert "bootstrap/daemon.py" in names
        assert not any(name.startswith("presentation/client/") for name in names)
        text = archive.read(f"{dist_info}/METADATA").decode("utf-8")
        names = archive.namelist()
        migrations = "infrastructure/persistence/migrations/"
        assert any(name.startswith(migrations + "settings/versions/0001_") for name in names)
        assert any(name.startswith(migrations + "state/versions/0010_") for name in names)
        assert "Requires-Dist: alembic\n" in text
        assert "Requires-Dist: sqlalchemy\n" in text
        assert "Name: aconsole" in text
        assert f"Version: {_VERSION}" in text
        entry_points = archive.read(f"{dist_info}/entry_points.txt").decode("utf-8")
        assert "aconsoled = bootstrap.daemon:main" in entry_points


def _install_candidate(runtime: Path, wheel: Path) -> Path:
    directory = runtime / "venv"
    venv.EnvBuilder(with_pip=True, system_site_packages=True, clear=True).create(directory)
    work = runtime / "work"
    work.mkdir()
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    installed = _run(
        [
            str(directory / "bin" / "python"),
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-index",
            str(wheel),
        ],
        cwd=work,
        env=env,
    )
    assert installed.returncode == 0, (installed.stdout, installed.stderr)
    return directory


def _probe_installed(directory: Path, metadata: _BuildMetadata) -> dict[str, object]:
    work = directory.parent / "work"
    script = (
        "import importlib.metadata, importlib.util, json, sys\n"
        f"names = {list(_PACKAGES)!r}\n"
        "result = {'version': importlib.metadata.version('aconsole'),\n"
        "          'packages': {name: importlib.util.find_spec(name).origin\n"
        "                       for name in names}}\n"
        "print(json.dumps(result, sort_keys=True))\n"
    )
    completed = _run(
        [str(directory / "bin" / "python"), "-I", "-c", script],
        cwd=work,
        env=_runtime_env(directory, directory.parent / "home"),
    )
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    decoded = msgspec.json.decode(completed.stdout.encode(), type=_Probe)
    assert decoded.version == metadata.version
    for package in _PACKAGES:
        origin = decoded.packages[package]
        assert origin
        assert Path(origin).is_relative_to(directory), (package, origin)
        assert not Path(origin).is_relative_to(_APP), (package, origin)
    return {"version": decoded.version, "packages": decoded.packages}


def _installed_daemon(
    runtime: Path,
    directory: Path,
    metadata: _BuildMetadata,
) -> dict[str, object]:
    home = runtime / "home"
    work = runtime / "work"
    bundle = runtime / "bundle"
    _ = shutil.copytree(_PACK / metadata.presentation.directory, bundle)
    settings = runtime / "settings.db"
    port = _free_port()
    process = subprocess.Popen(
        [str(directory / "bin" / "aconsoled")],
        cwd=work,
        env=_daemon_env(directory, home, settings, port, bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        health = _wait_health(process, port)
        assert health.status == "ok"
        assert health.ready is True
        response = _http_get(port, "/")
        assert response.status == 200
        assert response.body == (bundle / "index.html").read_bytes()
        html = response.body.decode("utf-8")
        references = _references(html)
        assert any(item.endswith(".js") for item in references), html
        assert any(item.endswith(".css") for item in references), html
        for reference in references:
            asset = _http_get(port, reference)
            assert asset.status == 200, reference
            assert asset.body == (bundle / reference.lstrip("/")).read_bytes()
        build = msgspec.json.decode(
            _http_get(port, "/build.json").body,
            type=_BundleMetadata,
        )
        assert build.build_id == metadata.build_id
        assert _http_get(port, "/missing.js").status == 404
        code, stdout, stderr = _stop(process)
        assert code == 0, (code, stdout, stderr)
        assert not _can_connect(port)
        return {
            "entrypoint": "aconsoled",
            "health": health.status,
            "ready": health.ready,
            "http_assets": len(references),
            "build_id": build.build_id,
            "exit_code": code,
            "port_released": True,
        }
    finally:
        if process.poll() is None:
            _ = process.kill()
            _ = process.communicate(timeout=5)


def _installed_browser(
    runtime: Path,
    directory: Path,
    metadata: _BuildMetadata,
) -> dict[str, object]:
    bundle = runtime / "bundle"
    port = _free_port()
    settings = runtime / "browser-settings.db"
    project = _git_repo(runtime / "browser-project")
    _ = (project / "tracked.txt").write_text("workspace needle\n", encoding="utf-8")
    _seed_browser_panels(project)
    env = _daemon_env(directory, runtime / "home", settings, port, bundle)
    agent_bins = runtime / "available-agents"
    agent_bins.mkdir()
    agent = agent_bins / "codex"
    _ = agent.write_text(
        """#!/bin/sh
if [ "$1" = app-server ]; then
    IFS= read -r initialize || exit 1
    printf '%s\\n' '{"id":1,"result":{"serverInfo":{"name":"smoke"}}}'
    IFS= read -r initialized && IFS= read -r request || exit 1
    case "$request" in *account/rateLimits/read*) ;; *) exit 1 ;; esac
    primary='"primary":{"usedPercent":23.5,"windowDurationMins":300}'
    secondary='"secondary":{"usedPercent":40,"windowDurationMins":10080}'
    printf '%s%s,%s%s\\n' '{"id":2,"result":{"rateLimits":{' "$primary" "$secondary" '}}}'
    exit 0
fi
[ -t 0 ] && [ -t 1 ] || exit 1
printf "PTY ready in %s\\n" "$PWD"
while IFS= read -r line; do printf "PTY reply: %s\\n" "$line"; done
""",
        encoding="utf-8",
    )
    agent.chmod(0o700)
    (agent_bins / "gemini").symlink_to("/usr/bin/true")
    env["ACONSOLE_LOCAL_AGENTS"] = "1"
    env["ACONSOLE_AGENT_SEARCH_PATH"] = str(agent_bins)
    _ = env.pop("ACONSOLE_PROJECT_ROOT", None)
    server = subprocess.Popen(
        [str(directory / "bin" / "aconsoled")],
        cwd=runtime / "work",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert _wait_health(server, port).ready
        script = _browser_script()
        completed = _run(
            [shutil.which("node") or "node", str(script)],
            cwd=_CLIENT,
            env={
                **os.environ,
                "PLAYWRIGHT_PATH": str(_CLIENT / "node_modules" / "playwright"),
                "SMOKE_URL": f"http://127.0.0.1:{port}/",
                "SMOKE_SCREENSHOTS": os.environ.get("G10_BROWSER_SCREENSHOTS", ""),
                "SMOKE_PROJECT": str(project),
            },
        )
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        result = msgspec.json.decode(completed.stdout.encode(), type=_BrowserResult)
        assert result.connection == "Готово", result
        assert result.sessions == 1, result
        assert result.panels == ["terminal", "plan", "diff", "concepts", "tokens", "index", "web"]
        assert result.errors == [], result
        assert result.build_id == metadata.build_id, result
        return {
            "connection": result.connection,
            "sessions": result.sessions,
            "panels": result.panels,
            "errors": result.errors,
            "build_id": result.build_id,
        }
    finally:
        if server.poll() is None:
            server.send_signal(signal.SIGTERM)
        try:
            code, _stdout, stderr = _communicate(server)
        except subprocess.TimeoutExpired:
            server.kill()
            code, _stdout, stderr = _communicate(server)
        assert code == 0, (code, stderr)


def _seed_browser_panels(project: Path) -> None:
    state = project / "state.db"
    upgrade(state)
    project_id = "prj_" + hashlib.sha256(bytes(project.resolve())).hexdigest()[:24]
    db = sqlite3.connect(state)
    try:
        _ = db.execute("""INSERT INTO plan_topologies
            (plan_id, project_id, title, phase, created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('browser-plan', ?, 'Browser plan', 'draft', 1, 1)""", (project_id,))
        _ = db.execute("""INSERT INTO plan_nodes
            (node_id, plan_id, node_key, level, title, status,
             created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('browser-node', 'browser-plan', 'L0-1', 0, 'Review browser workspace',
                    'pending', 1, 1)""")
        _ = db.execute("""INSERT INTO concept_documents
            (slug, project_id, title, status, created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('browser-concept', ?, 'Browser concept', 'draft', 1, 1)""", (project_id,))
        _ = db.execute("""INSERT INTO concept_revisions
            (revision_id, concept_slug, revision_num, research_mode, summary,
             markdown_content, author_role, created_at_epoch_ms)
            VALUES ('browser-revision', 'browser-concept', 1, 'manual', 'Summary',
                    'Persisted browser concept body', 'human', 1)""")
        _ = db.execute("""INSERT INTO token_usage_events
            (event_id, event_fingerprint, project_id, tab_id, agent_kind, model_name,
             source, fresh_input_tokens, recorded_at_epoch_ms)
            VALUES ('browser-event', 'browser-fingerprint', ?, 'tab', 'codex', 'model',
                    'hook', 1234, 1)""", (project_id,))
        db.commit()
    finally:
        db.close()


def _browser_script() -> Path:
    body = """
const { chromium } = require(process.env.PLAYWRIGHT_PATH);

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  const errors = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto(process.env.SMOKE_URL);
  await page.waitForSelector('[data-role="connection"][data-state="ready"]', { timeout: 10000 });
  const screenshots = process.env.SMOKE_SCREENSHOTS;
  const folder = page.getByRole("textbox", { name: "Папка проекта" });
  await folder.fill("not-an-absolute-path");
  await page.getByRole("button", { name: "Открыть проект", exact: true }).click();
  await page.getByRole("alert").filter({ hasText: "existing absolute path" }).waitFor();
  await folder.fill(process.env.SMOKE_PROJECT);
  if (screenshots) {
    await page.screenshot({ path: screenshots + "/setup-project.png" });
    await page.setViewportSize({ width: 700, height: 800 });
    await page.screenshot({ path: screenshots + "/setup-project-narrow.png" });
    await page.setViewportSize({ width: 1280, height: 800 });
  }
  await page.getByRole("button", { name: "Открыть проект", exact: true }).click();
  const installed = page.getByRole("button", { name: "Codex", exact: true });
  await page.getByRole("button", { name: "Gemini CLI", exact: true }).waitFor();
  await page.waitForSelector('[data-role="connection"][data-state="ready"]');
  if (screenshots) await page.screenshot({ path: screenshots + "/setup-profile.png" });
  // Choosing the profile reloads the page; the old one must not answer the next steps.
  await Promise.all([page.waitForEvent("load"), installed.click()]);
  await page.getByRole("button", { name: "Новая сессия", exact: true }).first().waitFor();
  await page.waitForSelector('[data-role="connection"][data-state="ready"]');
  const project = await page.evaluate(async () => {
    const response = await fetch("/bootstrap");
    return (await response.json()).projectId;
  });
  const rejectSocket = (projectId) => new Promise((resolve) => {
    const url = location.origin.replace(/^http/, "ws") + "/ws?project_id=" +
      encodeURIComponent(projectId);
    const socket = new WebSocket(url);
    socket.onopen = () => { socket.close(); resolve(false); };
    socket.onclose = () => resolve(true);
  });
  const unauthenticated = await browser.newPage();
  await unauthenticated.goto(process.env.SMOKE_URL + "build.json");
  if (!(await unauthenticated.evaluate(rejectSocket, project))) {
    throw new Error("anonymous connection to the selected project was not refused");
  }
  await unauthenticated.close();
  if (!(await page.evaluate(rejectSocket, project + "-foreign"))) {
    throw new Error("authenticated connection to a different project was not refused");
  }
  const connectionText = await page.locator('[data-role="connection"]').textContent();
  const connection = connectionText.replace("Связь: ", "");
  await page.locator(".project-add").click();
  await page.getByLabel("Название сессии").fill("Smoke session");
  if (screenshots) await page.screenshot({ path: screenshots + "/new-session.png" });
  await page.getByRole("button", { name: "Создать сессию", exact: true }).click();
  await page.getByRole("button", { name: "Smoke session", exact: true }).waitFor();
  await page.reload();
  await page.getByRole("button", { name: "Smoke session", exact: true }).waitFor();
  const sessions = await page.locator('[data-role="session-list"] [data-role="session"]').count();
  await page.getByRole("button", { name: "Smoke session", exact: true }).click();
  await page.waitForSelector('[data-view="shell"]');
  const initialTerminalHidden = await page
    .locator('section[data-panel="terminal"]')
    .evaluate((node) => node.hidden);
  if (initialTerminalHidden) {
    throw new Error("terminal panel stayed hidden after opening the workspace");
  }
  // 0.2.29: the agent of a session is a glass switch; checked means the server confirmed a running PTY.
  const start = page.getByRole("switch", { name: "Агент сессии", exact: true, checked: false });
  const stop = page.getByRole("switch", { name: "Агент сессии", exact: true, checked: true });
  const limits = page.getByRole("region", { name: "CLI limits" });
  await limits.getByText("No running CLI agents").waitFor();
  const output = (text) => page.locator(".xterm-rows").getByText(text, { exact: false });
  await start.click();
  await output("PTY ready in").waitFor();
  await output("browser-project").waitFor();
  await page.locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("hello agent");
  await page.keyboard.press("Enter");
  await output("PTY reply: hello agent").waitFor();
  await limits.getByText("76.5% left").waitFor();
  await limits.getByText("60% left").waitFor();
  const sidebar = page.getByRole("complementary", { name: "Сессии" });
  const card = await sidebar.boundingBox();
  const footer = await limits.boundingBox();
  if (!card || !footer || Math.abs(card.y + card.height - footer.y - footer.height) > 2) {
    throw new Error("CLI limits are not anchored to the bottom of the sidebar");
  }
  if (screenshots) {
    await page.emulateMedia({ colorScheme: "dark" });
    await page.screenshot({ path: screenshots + "/terminal-running.png" });
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: screenshots + "/terminal-running-light.png" });
    await page.setViewportSize({ width: 700, height: 800 });
    await page.screenshot({ path: screenshots + "/terminal-running-narrow.png" });
    await page.setViewportSize({ width: 1280, height: 800 });
  }
  await page.reload();
  await page.getByRole("button", { name: "Smoke session", exact: true }).click();
  await output("PTY reply: hello agent").waitFor();
  await stop.click();
  await page.getByRole("status").filter({ hasText: "Agent exited" }).waitFor();
  await limits.getByText("No running CLI agents").waitFor();
  const panels = [];
  for (const id of ["terminal", "plan", "diff", "concepts", "tokens", "index", "web"]) {
    const button = page.locator(`button.shell-tab[data-panel="${id}"]`);
    await button.click();
    if (await button.getAttribute("aria-pressed") !== "true") {
      throw new Error(`panel ${id} did not become active`);
    }
    const host = page.locator(`section[data-panel="${id}"]`);
    if (await host.evaluate((node) => node.hidden)) {
      throw new Error(`panel ${id} stayed hidden`);
    }
    if (id === "plan") {
      await host.getByText("Review browser workspace", {exact:true}).click();
      await host.locator('.plan-node[data-focus="true"]').waitFor();
    } else if (id === "diff") {
      await host.getByText("workspace needle", {exact:false}).waitFor();
    } else if (id === "concepts") {
      await host.getByText("Persisted browser concept body", {exact:true}).waitFor();
    } else if (id === "tokens") {
      await host.getByLabel("Scope").selectOption("session");
      await host.getByText("Codex did not accept the AConsole hooks").waitFor();
      await host.getByLabel("Scope").selectOption("project");
      await host.locator('.usage-view[data-dimension="project"]').waitFor();
    } else if (id === "index") {
      await host.getByRole("searchbox", {name: "Search code"}).fill("workspace needle");
      await host.getByRole("button", {name: "Search", exact:true}).click();
      const match = host.locator('.index-hit[data-path="tracked.txt"]');
      await match.getByText("workspace needle").waitFor();
    }
    if (screenshots && id !== "terminal") {
      await page.screenshot({path: screenshots + "/panel-" + id + ".png"});
    }
    panels.push(id);
    if (id !== "terminal") {
      await button.click();
      if (await page.locator('[data-view="shell"]').getAttribute("data-panel") !== "terminal") {
        throw new Error(`panel ${id} did not return to terminal`);
      }
    }
  }
  const build = await page.request.get(process.env.SMOKE_URL + "build.json");
  const buildId = (await build.json()).build_id;
  if (screenshots) {
    await page.screenshot({ path: screenshots + "/workspace-light.png" });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.screenshot({ path: screenshots + "/workspace-dark.png" });
    await page.setViewportSize({ width: 700, height: 800 });
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: screenshots + "/workspace-narrow.png" });
  }
  await browser.close();
  process.stdout.write(JSON.stringify({ connection, sessions, panels, errors, build_id: buildId }));
})().catch((error) => {
  process.stderr.write(String(error && error.stack || error));
  process.exit(1);
});
"""
    path = Path(tempfile.mkdtemp(prefix="aconsole-g10-browser-")) / "browser.cjs"
    _ = path.write_text(body, encoding="utf-8")
    return path


async def _journey(root: Path) -> dict[str, object]:
    root.mkdir(parents=True)
    repo = _git_repo(root / "repo")
    project = root / "project"
    project.mkdir()
    state = project / "state.db"
    upgrade(state)
    writer = _writer(state)
    uow = SqlitePlanUnitOfWork(_PROJECT, writer)
    manager = PtyManager()
    try:
        session = await CreateSession(
            SqliteSessionCreateUnitOfWork(
                _PROJECT,
                writer,
                DirectoryWorktreePreparer(),
            ),
            _Roots(project),
            _Profiles(),
        ).execute(_Principal(), _REQUEST, "G10 smoke", "smoke")
        assert session.project_id == _PROJECT
        assert session.status == "active"

        pty = await _pty_route(manager, root / "pty")
        approval = await _approval_route(state, writer)
        plan = await _plan_route(writer, uow)
        gate = await _gate_route(repo, writer, uow, plan)
        diff = _diff_route(repo, root / "diff")
        reconnect = await _reconnect_route()
        return {
            "project": {"id": _PROJECT, "root": str(project)},
            "session": {"id": session.session_id, "status": session.status},
            "pty": pty,
            "approval": approval,
            "plan": plan,
            "gate_blast": gate,
            "checkpoint_diff": diff,
            "reconnect": reconnect,
            "stop": {"resources_released": True},
        }
    finally:
        _ = await manager.stop(_SESSION)
        await writer.aclose()


async def _pty_route(manager: PtyManager, root: Path) -> dict[str, object]:
    root.mkdir()
    helper = root / "helper.py"
    _ = helper.write_text(
        "import os, sys, time\n"
        + f"os.write(1, {_PTY_MARKER!r} + b'\\n')\n"
        + "sys.stdin.buffer.readline()\n"
        + f"os.write(1, {_STREAM_MARKER.encode()!r} + b'\\n')\n"
        + "time.sleep(0.2)\n",
        encoding="ascii",
    )
    chunks = bytearray()

    def build(sink: Callable[[bytes], None]) -> PtySession:
        target = build_target("agent", root, runtime_mounts=(), allowed_programs=frozenset())
        spec = IsolatedPtyLaunch(
            _LocalLauncher(),
            target,
            (sys.executable, str(helper)),
            asyncio.get_running_loop().time() + _TIMEOUT,
        )
        return PtySession(spec, sink)

    handle = await manager.start(_SESSION, build)
    sink = chunks.extend
    _ = manager.subscribe(_SESSION, handle.pty_id, sink)
    await _until(lambda: _PTY_MARKER in chunks)
    session = manager.get_session(_SESSION, handle.pty_id)
    session.write_input(b"go\n")
    await _until(lambda: _STREAM_MARKER.encode() in chunks)
    code = await asyncio.wait_for(session.wait_closed(), _TIMEOUT)
    child = session.child
    assert child is not None
    _ = await asyncio.wait_for(child.wait(), _TIMEOUT)
    manager.unsubscribe(_SESSION, handle.pty_id)
    return {
        "marker": _PTY_MARKER.decode(),
        "stream": _STREAM_MARKER,
        "exit_code": code,
        "bytes": len(chunks),
        "reaped": child.returncode is not None,
    }


async def _approval_route(state: Path, writer: SqliteWriterThread) -> dict[str, object]:
    approval_id = "apr_g10_smoke"
    nonce = "nonce-g10"
    pending = ApprovalPending(
        approval_id=approval_id,
        nonce=nonce,
        project_id=_PROJECT,
        session_id=_SESSION,
        tab_id=_TAB,
        event_id="evt-g10",
        input_sha256="d" * 64,
        created_at_epoch_ms=_NOW_MS,
        hold_ms=540_000,
    )
    _seed_approval(state, pending)
    publisher = _Publisher()
    service = ResolveApproval(
        _ApprovalWriter(ApprovalRepository(), writer),
        clock=_Clock(_NOW_MS + 1000),
        publisher=publisher,  # type: ignore[arg-type]
    )
    _ = service.register(pending)
    result = await service.resolve(
        _ApprovalPrincipal(),
        approval_id,
        nonce,
        ApprovalDecision.ALLOW,
    )
    assert result.status is ApprovalStatus.APPROVED
    assert result.decision is ApprovalDecision.ALLOW
    return {
        "approval_id": approval_id,
        "decision": result.decision.value,
        "status": result.status.value,
        "published": len(publisher.results),
    }


async def _plan_route(
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
) -> dict[str, object]:
    await writer.submit(lambda connection: save_plan(connection, _seed_plan()))
    save = SaveDraftPlan(SqlitePlanDraftUnitOfWork(_PROJECT, writer))
    receipt = await save.execute(
        _PlanPrincipal(),
        _PLAN,
        "req_g10_draft",
        1,
        _draft(),
    )
    frozen = await FreezePlan(uow).execute(
        _PlanPrincipal(),
        _PLAN,
        _items(),
        _plan_edges(receipt),
    )
    assert frozen.phase is TopologyPhase.FROZEN
    assert frozen.baseline_nodes == 2
    node_id = receipt.node_id_by_key["A"]
    lease = await ClaimNode(uow).claim(_TabPrincipal(), node_id, 0, "lease-g10")
    assert lease.status is NodeStatus.IN_PROGRESS
    contract = frozen.contract_sha256
    assert contract is not None
    await writer.submit(
        lambda connection: _seed_attempt(
            connection,
            node_id,
            lease.attempts_used,
            contract,
        ),
    )
    step = await SubmitNodeStep(uow).submit(
        _TabPrincipal(),
        "att_g10_smoke",
        lease.fence,
        "req_g10_step",
        StepSubmission(L2StepCursor.SPEC, "e" * 64),
    )
    assert step.seq == 1
    assert step.step is L2StepCursor.SPEC
    return {
        "plan_id": _PLAN,
        "phase": frozen.phase.value,
        "baseline_nodes": frozen.baseline_nodes,
        "contract_sha256": contract,
        "claim_fence": lease.fence,
        "attempts_used": lease.attempts_used,
        "node_id": node_id,
        "l2_step": step.step.value,
        "l2_seq": step.seq,
        "fence": lease.fence,
    }


async def _gate_route(
    repo: Path,
    writer: SqliteWriterThread,
    uow: SqlitePlanUnitOfWork,
    plan: Mapping[str, object],
) -> dict[str, object]:
    head = _git(repo, "rev-parse", "HEAD")
    store = _GateStore()
    verifier = _Verifier(repo)
    use_case = EnqueueGateBlast(
        store,
        verifier,
        state_hash=lambda oid: _git(repo, "rev-parse", f"{oid}^{{tree}}"),
        timeout=10.0,
    )
    job = await use_case.enqueue(
        _Principal(),
        head,
        _profile(),
    )
    assert job.created is True
    finished = await asyncio.wait_for(use_case.wait(job.job_id), _TIMEOUT)
    assert finished is not None
    receipt = finished.receipt
    assert receipt is not None
    polled = await PollGateJob(store).poll(_Principal(), job.job_id)
    assert polled.status == "passed"
    node_id = plan["node_id"]
    attempt_id = "att_g10_smoke"
    fence = plan["fence"]
    assert isinstance(node_id, str)
    assert isinstance(fence, int)
    await writer.submit(
        lambda connection: _seed_gate_rows(connection, receipt, node_id, attempt_id),
    )
    from application.use_cases.apply_gate_verdict import ApplyGateVerdict

    applied = await ApplyGateVerdict(uow).apply(
        job.job_id,
        node_id,
        attempt_id,
        fence,
        receipt,
    )
    assert applied.passed is True
    assert applied.status is NodeStatus.DONE
    return {
        "job_id": job.job_id,
        "status": polled.status,
        "receipt_id": receipt.receipt_id,
        "verified_oid": receipt.verified_oid,
        "exit_code": receipt.exit_code,
        "applied_status": applied.status.value,
        "attempt_status": applied.attempt_status.value,
    }


def _diff_route(repo: Path, root: Path) -> dict[str, object]:
    root.mkdir()
    base = _git(repo, "rev-parse", "HEAD")
    target = repo / "tracked.txt"
    _ = target.write_text("after\n", encoding="utf-8")
    checkpoint = CheckpointEngine().create_shadow_checkpoint(repo)
    diff_text = _git(repo, "diff", base, checkpoint.oid)
    diff_dir = repo / "reports"
    diff_dir.mkdir(exist_ok=True)
    diff_path = diff_dir / "checkpoint.diff"
    _ = diff_path.write_text(diff_text, encoding="utf-8")
    reader = ScopedDiffReader(_PROJECT, repo, scope=("reports",))
    stored = reader.read(_PROJECT, "reports/checkpoint.diff")
    assert "+after" in stored
    assert checkpoint.ref.startswith("refs/aconsole/checkpoints/")
    return {
        "checkpoint_ref": checkpoint.ref,
        "checkpoint_oid": checkpoint.oid,
        "diff_bytes": len(stored.encode("utf-8")),
        "diff_path": "reports/checkpoint.diff",
    }


async def _reconnect_route() -> dict[str, object]:
    router = RpcRouter()
    snapshots: list[int] = []

    async def snapshot(principal: object, params: object) -> SnapshotEnvelope:
        del principal, params
        seq = 9 if snapshots else 7
        snapshots.append(seq)
        return SnapshotEnvelope(
            epoch="g10",
            snapshot=AppSnapshot(
                seq=seq,
                sessions=(
                    SessionSnapshot(
                        session_id=_SESSION,
                        project_id=_PROJECT,
                        title=f"seq-{seq}",
                        status="active",
                    ),
                ),
                nodes=(),
            ),
        )

    async def catchup(principal: object, params: object) -> dict[str, object]:
        del principal
        since = _field(params, "since_seq")
        if since == 7:
            return {"resync_required": True, "latest_seq": 9}
        return {"epoch": "g10", "latest_seq": 9, "events": []}

    router.register("app.snapshot", None, snapshot)
    router.register("events.catchup", None, catchup)
    gateway = LoopbackGateway(
        WsGateway(
            router,
            allowed_origins=frozenset({"http://127.0.0.1"}),
            hello_epoch="g10",
        )
    )
    endpoint = await gateway.start(
        AppConfig(host="127.0.0.1", port=0, allowed_origins=frozenset({"http://127.0.0.1"})),
    )
    try:
        first_reader, first_writer = await _open_websocket(
            endpoint.host,
            endpoint.port,
            _PROJECT,
        )
        hello = await _read_json(first_reader)
        assert hello["method"] == "events.hello"
        first = await _request(first_reader, first_writer, 1, "app.snapshot", {})
        assert _mapping(_mapping(first["result"])["snapshot"])["seq"] == 7
        first_writer.close()
        await first_writer.wait_closed()

        second_reader, second_writer = await _open_websocket(
            endpoint.host,
            endpoint.port,
            _PROJECT,
        )
        hello = await _read_json(second_reader)
        assert hello["method"] == "events.hello"
        resync = await _request(
            second_reader,
            second_writer,
            10,
            "events.catchup",
            {"since_seq": 7, "epoch": "g10"},
        )
        assert _mapping(resync["result"])["resync_required"] is True
        refreshed = await _request(second_reader, second_writer, 11, "app.snapshot", {})
        assert _mapping(_mapping(refreshed["result"])["snapshot"])["seq"] == 9
        caught = await _request(
            second_reader,
            second_writer,
            12,
            "events.catchup",
            {"since_seq": 9, "epoch": "g10"},
        )
        assert _mapping(caught["result"])["latest_seq"] == 9
        second_writer.close()
        await second_writer.wait_closed()
        return {
            "first_snapshot_seq": 7,
            "resync_required": True,
            "second_snapshot_seq": 9,
            "catchup_latest_seq": 9,
            "snapshots": snapshots,
        }
    finally:
        await gateway.aclose()


def _seed_approval(path: Path, card: ApprovalPending) -> None:
    connection = open_project_writer(path)
    try:
        _ = connection.execute(
            " ".join(
                (
                    "INSERT OR IGNORE INTO work_sessions (",
                    "session_id, project_id, title, worktree_path, status, writer_tab_id,",
                    "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
                    "created_at_epoch_ms, updated_at_epoch_ms)",
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ),
            ),
            (
                card.session_id,
                card.project_id,
                "G10 approval session",
                f"/worktrees/{card.session_id}",
                "active",
                None,
                0,
                0,
                None,
                None,
                card.created_at_epoch_ms,
                card.created_at_epoch_ms,
            ),
        ).close()
        _ = connection.execute(
            " ".join(
                (
                    "INSERT INTO approvals (",
                    "approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
                    "input_sha256, status, created_at_epoch_ms)",
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ),
            ),
            (
                card.approval_id,
                card.session_id,
                card.nonce,
                card.tab_id,
                "Bash",
                "rm -rf build",
                card.input_sha256,
                "pending",
                card.created_at_epoch_ms,
            ),
        ).close()
    finally:
        connection.close()


def _seed_plan() -> PlanAggregate:
    root = PlanNode(
        node_id="nod_g10_root",
        plan_id=_PLAN,
        node_key="ROOT",
        level=0,
        paths=("src",),
        title="Root",
        gate_profile=_GATE,
        status=NodeStatus.PENDING,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )
    return PlanAggregate(
        topology=PlanTopology(_PLAN, "G10 smoke plan", draft_revision=1),
        nodes=(root,),
        edges=(),
        project_id=_PROJECT,
        created_at_epoch_ms=_NOW_MS,
        updated_at_epoch_ms=_NOW_MS,
    )


def _draft() -> DraftGraph:
    return DraftGraph(
        nodes=(
            DraftNode("ROOT", 0, ("src",), title="Root", gate_profile=_GATE),
            DraftNode("A", 1, ("src/a.py",), title="A", parent_key="ROOT"),
        ),
        edges=(),
        title="G10 smoke draft",
    )


def _items() -> tuple[FreezeContractItem, ...]:
    return (
        FreezeContractItem(
            "ROOT",
            0,
            ("src",),
            invariants="stable",
            gate_profile=_GATE,
            artifact_paths=("reports/g10.md",),
        ),
        FreezeContractItem("A", 1, ("src/a.py",), parent_paths=("src",)),
    )


def _plan_edges(receipt: DraftReceipt) -> tuple[PlanEdge, ...]:
    del receipt
    return ()


def _seed_attempt(
    connection: sqlite3.Connection,
    node_id: str,
    attempt_no: int,
    contract: str,
) -> None:
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO node_attempts (",
                "attempt_id, node_id, attempt_no, base_oid,",
                "contract_sha256, status, failure_reason,",
                "started_at_epoch_ms, ended_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            "att_g10_smoke",
            node_id,
            attempt_no,
            "a" * 40,
            contract,
            AttemptStatus.RUNNING.value,
            None,
            _NOW_MS,
            None,
        ),
    ).close()


def _seed_gate_rows(
    connection: sqlite3.Connection,
    receipt: GateReceipt,
    node_id: str,
    attempt_id: str,
) -> None:
    payload = json.dumps(
        {
            "verdict": "passed",
            "state_hash": receipt.state_hash,
            "verified_oid": receipt.verified_oid,
            "requested_oid": receipt.requested_oid,
            "receipt_id": receipt.receipt_id,
        },
        sort_keys=True,
    )
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO async_jobs (",
                "job_id, kind, ref_id, status, progress_pct, stage_label,",
                "result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms)",
                "VALUES (?, 'gate_blast', ?, 'succeeded', 100, 'finished', ?, NULL, ?, ?)",
            ),
        ),
        (receipt.job_id, node_id, payload, _NOW_MS, _NOW_MS),
    ).close()
    _ = connection.execute(
        " ".join(
            (
                "INSERT INTO gate_receipts (",
                "receipt_id, attempt_id, tier, verified_commit_oid,",
                "state_hash, passed, output_log, created_at_epoch_ms)",
                "VALUES (?, ?, 2, ?, ?, 1, ?, ?)",
            ),
        ),
        (
            receipt.receipt_id,
            attempt_id,
            receipt.verified_oid,
            receipt.state_hash,
            receipt.log,
            _NOW_MS,
        ),
    ).close()


@dataclass(frozen=True, slots=True)
class _Stage:
    name: str
    stack: str
    argv: tuple[str, ...]
    sandbox: str


@dataclass(frozen=True, slots=True)
class _Profile:
    version: int = 1
    fail_fast: bool = False
    stages: tuple[_Stage, ...] = (
        _Stage("smoke", "python", ("python", "-c", "raise SystemExit(0)"), "bwrap_ro"),
    )
    tool_versions: Mapping[str, str] = field(
        default_factory=lambda: {"python": "3.15.1"},
    )


def _profile() -> _Profile:
    return _Profile()


def _git(repo: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=repo,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _git_repo(root: Path) -> Path:
    root.mkdir()
    _ = _git(root, "init", "-q")
    _ = (root / "tracked.txt").write_text("before\n", encoding="utf-8")
    _ = _git(root, "add", "tracked.txt")
    _ = _git(root, "commit", "-q", "-m", "base")
    return root


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "AConsole G10",
            "GIT_AUTHOR_EMAIL": "g10@example.invalid",
            "GIT_COMMITTER_NAME": "AConsole G10",
            "GIT_COMMITTER_EMAIL": "g10@example.invalid",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    return env


def _writer(path: Path) -> SqliteWriterThread:
    writer = SqliteWriterThread(path, connect=open_project_writer)
    writer.start()
    return writer


def _field(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        return cast("Mapping[str, object]", value).get(name)
    return getattr(value, name, None)


def _mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast("Mapping[str, object]", value)


async def _open_websocket(
    host: str,
    port: int,
    project_id: str,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection(host, port)
    key = base64.b64encode(b"0123456789abcdef").decode("ascii")
    request = (
        f"GET /ws?project_id={project_id} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "Origin: http://127.0.0.1\r\n\r\n"
    )
    writer.write(request.encode("ascii"))
    await writer.drain()
    header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _TIMEOUT)
    assert b" 101 " in header, header
    return reader, writer


async def _read_json(reader: asyncio.StreamReader) -> dict[str, object]:
    opcode, payload = await asyncio.wait_for(_read_frame(reader), _TIMEOUT)
    assert opcode == 0x1, opcode
    return msgspec.json.decode(payload, type=dict[str, object])


async def _request(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    request_id: int,
    method: str,
    params: Mapping[str, object],
) -> dict[str, object]:
    writer.write(
        _client_frame(
            0x1,
            json.dumps(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            ).encode(),
        )
    )
    await writer.drain()
    while True:
        payload = await _read_json(reader)
        if payload.get("id") == request_id:
            return payload


def _client_frame(opcode: int, payload: bytes) -> bytes:
    mask = b"\xaa\xbb\xcc\xdd"
    header = bytearray((0x80 | opcode,))
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length <= 0xFFFF:
        header.append(0x80 | 126)
        header.extend(length.to_bytes(2, "big"))
    else:
        header.append(0x80 | 127)
        header.extend(length.to_bytes(8, "big"))
    header.extend(mask)
    body = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
    return bytes(header) + body


async def _read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    first, second = await reader.readexactly(2)
    opcode = first & 0x0F
    length = second & 0x7F
    if length == 126:
        length = int.from_bytes(await reader.readexactly(2), "big")
    elif length == 127:
        length = int.from_bytes(await reader.readexactly(8), "big")
    payload = await reader.readexactly(length)
    return opcode, payload


async def _until(predicate: object, timeout: float = _TIMEOUT) -> None:
    assert callable(predicate)
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


def _read_sums(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line == "":
            continue
        digest, separator, name = line.partition("  ")
        assert separator == "  ", line
        assert re.fullmatch(r"[0-9a-f]{64}", digest), line
        entries[name] = digest
    return entries


def _references(html: str) -> list[str]:
    found: list[str] = []
    for match in _REFERENCE.finditer(html):
        path = match.group(1).split("?", 1)[0]
        if path != "/":
            found.append(path)
    return found


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle_digest(bundle: Path) -> tuple[str, dict[str, str]]:
    files = [
        path
        for path in bundle.rglob("*")
        if path.is_file() and path.relative_to(bundle).as_posix() not in {"build.json", "BUILD_ID"}
    ]
    files.sort(key=lambda path: path.relative_to(bundle).as_posix())
    digest = hashlib.sha256()
    hashes: dict[str, str] = {}
    for path in files:
        relative = path.relative_to(bundle).as_posix()
        file_hash = _sha256(path)
        hashes[relative] = file_hash
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(file_hash))
    return (digest.hexdigest(), hashes)


def _runtime_env(directory: Path, home: Path) -> dict[str, str]:
    return {
        "PATH": f"{directory / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "HOME": str(home),
        "TMPDIR": str(home / "tmp"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "PYTHONPATH": sysconfig.get_path("purelib"),
        "PYTHONNOUSERSITE": "1",
        "PYTHONSAFEPATH": "1",
        "PYTHON_GIL": "1",
    }


def _daemon_env(
    directory: Path,
    home: Path,
    settings: Path,
    port: int,
    bundle: Path,
) -> dict[str, str]:
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    env = _runtime_env(directory, home)
    extra = directory.parent / "extra"
    extra.mkdir(exist_ok=True)
    _ = (extra / "keyring.py").write_text(
        "def get_password(service, account):\n"
        + "    del service, account\n"
        + "    return 'g10-settings-key'\n",
        encoding="utf-8",
    )
    env["PYTHONPATH"] = f"{extra}:{env['PYTHONPATH']}"
    env.update(
        {
            "ACONSOLE_SETTINGS_DB": str(settings),
            "ACONSOLE_HOST": "127.0.0.1",
            "ACONSOLE_PORT": str(port),
            "ACONSOLE_CLIENT_DIR": str(bundle),
        },
    )
    return env


def _run(
    args: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
        timeout=600.0,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        address = cast("tuple[str, int]", sock.getsockname())
        return address[1]


def _can_connect(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def _http_get(port: int, target: str) -> _Response:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", target)
        response = connection.getresponse()
        body = response.read()
        headers = {name.lower(): value for name, value in response.getheaders()}
        return _Response(response.status, headers, body)
    finally:
        connection.close()


def _wait_health(process: subprocess.Popen[str], port: int) -> _Health:
    deadline = time.monotonic() + 30.0
    last = "no response"
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            _code, stdout, stderr = _communicate(process)
            raise AssertionError(f"daemon exited {_code}\n{stdout}\n{stderr}")
        try:
            response = _http_get(port, "/health")
        except OSError as error:
            last = str(error)
        else:
            if response.status == 200:
                return msgspec.json.decode(response.body, type=_Health)
            last = f"HTTP {response.status}"
        time.sleep(0.05)
    raise AssertionError(f"daemon did not become ready: {last}")


def _stop(process: subprocess.Popen[str]) -> tuple[int, str, str]:
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
    return _communicate(process)


def _communicate(process: subprocess.Popen[str]) -> tuple[int, str, str]:
    try:
        stdout, stderr = process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
    code = process.returncode
    assert code is not None
    return (code, stdout or "", stderr or "")


def _candidate(metadata: _BuildMetadata) -> dict[str, object]:
    return {
        "git_head": _git_head(),
        "git_tree": _git_tree(),
        "build_id": metadata.build_id,
        "cwd": str(_APP),
    }


def _git_head() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=_APP,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else "unknown"


def _git_tree() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD^{tree}"],
        cwd=_APP,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else "unknown"


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "platform": os.uname().release,
        "node": _version_line(["node", "--version"]),
        "npm": _version_line(["npm", "--version"]),
        "playwright": _version_line(["./node_modules/.bin/playwright", "--version"]),
    }


def _version_line(argv: list[str]) -> str:
    completed = subprocess.run(
        argv,
        cwd=_CLIENT,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() or completed.stderr.strip() or "missing"


def _write_json(path: Path, value: object) -> None:
    _ = path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _assert_evidence(evidence: Mapping[str, object]) -> None:
    artifacts = evidence["artifacts"]
    installed = evidence["installed"]
    daemon = evidence["daemon"]
    browser = evidence["browser"]
    journey = evidence["journey"]
    assert isinstance(artifacts, Mapping)
    assert isinstance(installed, Mapping)
    assert isinstance(daemon, Mapping)
    assert isinstance(browser, Mapping)
    assert isinstance(journey, Mapping)
    assert artifacts["build_id"]
    assert installed["version"] == _VERSION
    assert daemon["ready"] is True
    assert daemon["exit_code"] == 0
    assert browser["connection"] == "Готово"
    assert browser["errors"] == []
    assert _mapping(journey["approval"])["status"] == "approved"
    assert _mapping(journey["gate_blast"])["status"] == "passed"
    assert _mapping(journey["reconnect"])["resync_required"] is True
    assert _mapping(journey["stop"])["resources_released"] is True


class _Clock:
    def __init__(self, now: int) -> None:
        self.now: int = now

    def now_ms(self) -> int:
        return self.now


@dataclass(frozen=True, slots=True)
class _ApprovalPrincipal:
    project_id: str = _PROJECT
    session_id: str = _SESSION
    tab_id: str = _TAB
    digest: str = "d" * 64


@dataclass(frozen=True, slots=True)
class _PlanPrincipal:
    project_id: str = _PROJECT
    actor_id: str = _ACTOR
    actor: ActorRole = ActorRole.HUMAN


__all__: list[str] = []
