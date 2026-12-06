"""B04: open E3 only for an explicit diagnostic command.

The first test reads a real E1 contour before any E3 worker exists, then runs
one profile command and checks that it returns one ordered report and releases
the worker. The timeout tests use both a real I18 subprocess and a runner that
ignores its deadline. The cleanup tests prove that cancellation and the
``release_e3`` hook leave an empty task registry before E2 is stopped.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import os
import shutil
import signal
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeGuard

import pytest

from application.interfaces.outbound.analysis_target import AnalysisTarget
from application.interfaces.outbound.ci_profile_runner_protocol import (
    ICiProfileRunner,
    VerifiedCiProfile,
)
from application.use_cases.read_app_snapshot import Principal
from bootstrap.diagnostic_lifecycle import DiagnosticLifecycle
from bootstrap.diagnostic_lifecycle_dto import DiagnosticRequest
from bootstrap.feature_lifecycle import FeatureHandle, FeatureLifecycle, FeatureName
from bootstrap.feature_registry import FeatureRegistry
from bootstrap.ingest_enums import FeatureState
from bootstrap.project_lifecycle import ProjectLifecycle
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.quality.ci_profile_report_dto import (
    CiProfileReport,
    CiRunStatus,
    CiStageResult,
)
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.quality.analysis_profile_runner import AnalysisProfileRunner
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio

_PROJECT = "prj_b04"
_TIMEOUT = 5.0
_SLEEP_CODE = (
    "import os,signal,sys,time,pathlib; "
    "signal.signal(signal.SIGTERM, lambda s, f: ("
    "pathlib.Path(sys.argv[2]).write_text(str(s), encoding='utf-8'), os._exit(0))); "
    "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8'); "
    "time.sleep(30)"
)


@dataclass(frozen=True, slots=True)
class _Stage:
    name: str
    stack: str = "python"
    argv: tuple[str, ...] = ()
    sandbox: str = "bwrap_ro"


@dataclass(frozen=True, slots=True)
class _Profile:
    version: int = 1
    fail_fast: bool = False
    stages: tuple[_Stage, ...] = ()


@dataclass
class _FixedRunner:
    report: CiProfileReport
    calls: int = 0
    profile: VerifiedCiProfile | None = None
    target: AnalysisTarget | None = None
    deadline: float | None = None

    async def run_profile(
        self,
        profile: VerifiedCiProfile,
        *,
        target: AnalysisTarget,
        deadline: float,
    ) -> CiProfileReport:
        self.calls += 1
        self.profile = profile
        self.target = target
        self.deadline = deadline
        return self.report


@dataclass
class _HangingRunner:
    started: asyncio.Event = field(default_factory=asyncio.Event)
    calls: int = 0
    cancelled: bool = False

    async def run_profile(
        self,
        profile: VerifiedCiProfile,
        *,
        target: AnalysisTarget,
        deadline: float,
    ) -> CiProfileReport:
        _ = (profile, target, deadline)
        self.calls += 1
        _ = self.started.set()
        try:
            _ = await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise AssertionError("hanging runner returned")


@dataclass
class _Services:
    runner: ICiProfileRunner
    calls: int = 0

    def analysis(self) -> ICiProfileRunner:
        self.calls += 1
        return self.runner


@dataclass
class _FailingRunner:
    calls: int = 0

    async def run_profile(
        self,
        profile: VerifiedCiProfile,
        *,
        target: AnalysisTarget,
        deadline: float,
    ) -> CiProfileReport:
        _ = (profile, target, deadline)
        self.calls += 1
        raise RuntimeError("injected profile failure")


@dataclass
class _E2Factory:
    starts: int = 0
    stops: int = 0

    async def start(self, session: WorkSession) -> FeatureHandle:
        self.starts += 1
        return FeatureHandle(session.session_id, FeatureName.CLI, object())

    async def stop(self, session_id: str) -> None:
        del session_id
        self.stops += 1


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


@pytest.mark.thread_unsafe
def test_plain_read_opens_nothing_and_one_command_returns_one_report(
    tmp_path: Path,
) -> None:
    asyncio.run(_normal_command(tmp_path))


@pytest.mark.thread_unsafe
def test_runner_error_clears_worker_and_publishes_safe_reason(tmp_path: Path) -> None:
    asyncio.run(_failure(tmp_path))


@pytest.mark.thread_unsafe
def test_timeout_reaps_the_subprocess_and_empties_the_task_registry(
    tmp_path: Path,
) -> None:
    asyncio.run(_real_timeout(tmp_path))


@pytest.mark.thread_unsafe
def test_outer_deadline_cancels_a_runner_that_ignores_it(tmp_path: Path) -> None:
    asyncio.run(_outer_timeout(tmp_path))


@pytest.mark.thread_unsafe
def test_caller_cancel_releases_the_worker(tmp_path: Path) -> None:
    asyncio.run(_caller_cancel(tmp_path))


@pytest.mark.thread_unsafe
def test_release_e3_runs_before_release_e2_and_stops_the_worker(tmp_path: Path) -> None:
    asyncio.run(_stop_order(tmp_path))


@pytest.mark.thread_unsafe
def test_inactive_project_and_invalid_deadline_start_no_worker(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _normal_command(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    statuses = FeatureRegistry()
    runner = _FixedRunner(
        CiProfileReport(
            CiRunStatus.PASSED,
            (
                CiStageResult("tests", CiRunStatus.PASSED, 0, "ok", ()),
                CiStageResult("lint", CiRunStatus.PASSED, 0, "ok", ()),
            ),
        )
    )
    services = _Services(runner)
    diagnostics = DiagnosticLifecycle(services, projects=projects, registry=statuses)
    e2 = _E2Factory()
    features = FeatureLifecycle({FeatureName.CLI: e2}, registry=FeatureRegistry())
    session = _session(root)
    profile = _profile("lint", "tests")
    target = AnalysisTarget(str(root))
    request = DiagnosticRequest(_PROJECT, profile, target)
    try:
        resources = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        assert _scalar(resources, "SELECT 1") == 1
        assert services.calls == 0
        assert runner.calls == 0
        assert e2.starts == 0
        assert diagnostics.active_project_ids == ()
        assert diagnostics.task_count() == 0
        assert diagnostics.status.state is FeatureState.STOPPED

        deadline = asyncio.get_running_loop().time() + _TIMEOUT
        report = await diagnostics.run_diagnostics(request, deadline=deadline)

        assert report.status is CiRunStatus.PASSED
        assert [stage.name for stage in report.stages] == ["lint", "tests"]
        assert all(stage.status is CiRunStatus.PASSED for stage in report.stages)
        assert services.calls == 1
        assert runner.calls == 1
        assert runner.profile is profile
        assert runner.target is target
        assert runner.deadline == deadline
        assert e2.starts == 0
        assert diagnostics.active_project_ids == ()
        assert diagnostics.pending_tasks == ()
        assert diagnostics.task_count(_PROJECT) == 0
        assert diagnostics.status.state is FeatureState.STOPPED

        handle = await features.activate(session, FeatureName.CLI)
        assert handle.feature is FeatureName.CLI
        assert e2.starts == 1
        assert diagnostics.task_count() == 0
    finally:
        await diagnostics.stop_all()
        await features.stop_session(session.session_id)
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _failure(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    statuses = FeatureRegistry()
    runner = _FailingRunner()
    services = _Services(runner)
    diagnostics = DiagnosticLifecycle(services, projects=projects, registry=statuses)
    request = DiagnosticRequest(_PROJECT, _profile("lint"), AnalysisTarget(str(root)))
    try:
        _ = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        with pytest.raises(RuntimeError, match="injected profile failure"):
            _ = await diagnostics.run_diagnostics(
                request,
                deadline=asyncio.get_running_loop().time() + _TIMEOUT,
            )

        assert services.calls == 1
        assert runner.calls == 1
        assert diagnostics.active_project_ids == ()
        assert diagnostics.pending_tasks == ()
        assert diagnostics.task_count() == 0
        failed = diagnostics.status
        assert failed.state is FeatureState.UNAVAILABLE
        assert failed.reason == "diagnostics_run_failed"
        assert failed.details["type"] == "RuntimeError"
        assert "injected profile failure" not in repr(failed)
    finally:
        await diagnostics.stop_all()
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _real_timeout(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    statuses = FeatureRegistry()
    pid_path = tmp_path / "child.pid"
    signal_path = tmp_path / "child.signal"
    runner = AnalysisProfileRunner(_LocalLauncher(), _analysis_target)
    services = _Services(runner)
    diagnostics = DiagnosticLifecycle(services, projects=projects, registry=statuses)
    e2 = _E2Factory()
    features = FeatureLifecycle({FeatureName.CLI: e2}, registry=FeatureRegistry())
    session = _session(root)
    profile = _sleep_profile(pid_path, signal_path)
    request = DiagnosticRequest(_PROJECT, profile, AnalysisTarget(str(root)))
    try:
        _ = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        started = time.monotonic()
        deadline = asyncio.get_running_loop().time() + 1.5
        run = asyncio.create_task(diagnostics.run(request, deadline=deadline))
        pid = await _published_pid(pid_path)
        assert _running(pid)
        report = await run

        assert report.status is CiRunStatus.TIMED_OUT
        assert [stage.status for stage in report.stages] == [CiRunStatus.TIMED_OUT]
        assert report.stages[0].exit_code is None
        assert report.stages[0].output == ""
        assert _reaped(pid)
        assert signal_path.read_text(encoding="utf-8").strip() == str(signal.SIGTERM)
        assert time.monotonic() - started < 10
        assert diagnostics.active_project_ids == ()
        assert diagnostics.pending_tasks == ()
        assert diagnostics.task_count() == 0
        assert diagnostics.status.state is FeatureState.STOPPED

        _ = await features.activate(session, FeatureName.CLI)
        assert e2.starts == 1
        assert diagnostics.task_count() == 0
    finally:
        await diagnostics.stop_all()
        await features.stop_session(session.session_id)
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _outer_timeout(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    statuses = FeatureRegistry()
    runner = _HangingRunner()
    diagnostics = DiagnosticLifecycle(runner=runner, projects=projects, registry=statuses)
    profile = _profile("lint", "tests")
    request = DiagnosticRequest(_PROJECT, profile, AnalysisTarget(str(root)))
    try:
        _ = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        deadline = asyncio.get_running_loop().time() + 0.2
        run = asyncio.create_task(diagnostics.run_diagnostics(request, deadline=deadline))
        _ = await asyncio.wait_for(runner.started.wait(), _TIMEOUT)
        report = await run

        assert report.status is CiRunStatus.TIMED_OUT
        assert [stage.name for stage in report.stages] == ["lint", "tests"]
        assert all(stage.status is CiRunStatus.TIMED_OUT for stage in report.stages)
        assert runner.cancelled
        assert diagnostics.active_project_ids == ()
        assert diagnostics.pending_tasks == ()
        assert diagnostics.task_count(_PROJECT) == 0
    finally:
        await diagnostics.stop_all()
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _caller_cancel(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    runner = _HangingRunner()
    diagnostics = DiagnosticLifecycle(runner=runner, projects=projects, registry=FeatureRegistry())
    request = DiagnosticRequest(_PROJECT, _profile("lint"), AnalysisTarget(str(root)))
    try:
        _ = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        run = asyncio.create_task(
            diagnostics.run_diagnostics(
                request,
                deadline=asyncio.get_running_loop().time() + _TIMEOUT,
            )
        )
        _ = await asyncio.wait_for(runner.started.wait(), _TIMEOUT)
        assert diagnostics.active_project_ids == (_PROJECT,)
        assert diagnostics.task_count(_PROJECT) == 1

        _ = run.cancel()
        with pytest.raises(asyncio.CancelledError):
            _ = await run

        assert runner.cancelled
        assert diagnostics.active_project_ids == ()
        assert diagnostics.pending_tasks == ()
        assert diagnostics.task_count() == 0
    finally:
        await diagnostics.stop_all()
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _stop_order(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    registry = ProjectDbRegistry(lambda _: database, runtime_dir)
    runner = _HangingRunner()
    e2 = _E2Factory()
    features = FeatureLifecycle({FeatureName.CLI: e2}, registry=FeatureRegistry())
    session = _session(root)
    events: list[tuple[str, int, tuple[str, ...]]] = []
    diagnostics: DiagnosticLifecycle

    async def release_e3(project_id: str) -> None:
        events.append(("e3", diagnostics.task_count(project_id), diagnostics.active_project_ids))
        await diagnostics.stop(project_id)

    async def release_e2(project_id: str) -> None:
        events.append(("e2", diagnostics.task_count(project_id), diagnostics.active_project_ids))
        assert runner.cancelled
        await features.stop_session(session.session_id)

    projects = ProjectLifecycle(
        registry,
        release_e3=release_e3,
        release_e2=release_e2,
    )
    diagnostics = DiagnosticLifecycle(
        runner=runner,
        projects=projects,
        registry=FeatureRegistry(),
    )
    request = DiagnosticRequest(_PROJECT, _profile("lint"), AnalysisTarget(str(root)))
    run: asyncio.Task[CiProfileReport] | None = None
    try:
        _ = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        _ = await features.activate(session, FeatureName.CLI)
        assert e2.starts == 1
        run = asyncio.create_task(
            diagnostics.run_diagnostics(
                request,
                deadline=asyncio.get_running_loop().time() + 30.0,
            )
        )
        _ = await asyncio.wait_for(runner.started.wait(), _TIMEOUT)
        assert diagnostics.active_project_ids == (_PROJECT,)
        assert diagnostics.task_count(_PROJECT) == 1

        await projects.deactivate(_PROJECT)

        assert run.done()
        with contextlib.suppress(asyncio.CancelledError):
            _ = await run
        assert events == [
            ("e3", 1, (_PROJECT,)),
            ("e2", 0, ()),
        ]
        assert runner.cancelled
        assert e2.stops == 1
        assert diagnostics.active_project_ids == ()
        assert diagnostics.task_count() == 0
        assert diagnostics.status.state is FeatureState.STOPPED
    finally:
        if run is not None and not run.done():
            _ = run.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                _ = await run
        await diagnostics.stop_all()
        await features.stop_session(session.session_id)
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _refusals(tmp_path: Path) -> None:
    root, database = _database(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    statuses = FeatureRegistry()
    runner = _FixedRunner(
        CiProfileReport(
            CiRunStatus.PASSED,
            (CiStageResult("lint", CiRunStatus.PASSED, 0, "", ()),),
        )
    )
    services = _Services(runner)
    diagnostics = DiagnosticLifecycle(services, projects=projects, registry=statuses)
    profile = _profile("lint")
    target = AnalysisTarget(str(root))
    request = DiagnosticRequest(_PROJECT, profile, target)
    try:
        with pytest.raises(AconsoleError) as inactive:
            _ = await diagnostics.run_diagnostics(
                request,
                deadline=asyncio.get_running_loop().time() + _TIMEOUT,
            )

        assert inactive.value.code is ErrorCode.SERVER_BUSY
        assert inactive.value.details["check"] == "project"
        assert services.calls == 0
        assert runner.calls == 0
        assert diagnostics.active_project_ids == ()

        _ = await projects.activate(_PROJECT, Principal(project_id=_PROJECT))
        with pytest.raises(AconsoleError) as bad_deadline:
            _ = await diagnostics.run_diagnostics(request, deadline=math.nan)

        assert bad_deadline.value.code is ErrorCode.INVALID_PARAMS
        assert bad_deadline.value.details["check"] == "deadline"
        assert services.calls == 0

        with pytest.raises(AconsoleError) as bad_project:
            _ = await diagnostics.run_diagnostics(
                DiagnosticRequest("", profile, target),
                deadline=asyncio.get_running_loop().time() + _TIMEOUT,
            )

        assert bad_project.value.code is ErrorCode.INVALID_PARAMS
        assert bad_project.value.details["check"] == "project"
        assert services.calls == 0
        assert diagnostics.task_count() == 0

        await diagnostics.stop(_PROJECT)
        await diagnostics.stop(_PROJECT)
        assert diagnostics.active_project_ids == ()
    finally:
        await diagnostics.stop_all()
        await projects.deactivate(_PROJECT)
        shutil.rmtree(runtime_dir, ignore_errors=True)


def _profile(*names: str) -> _Profile:
    return _Profile(stages=tuple(_Stage(name) for name in names))


def _sleep_profile(pid_path: Path, signal_path: Path) -> _Profile:
    return _Profile(
        stages=(
            _Stage(
                "tests",
                argv=(sys.executable, "-c", _SLEEP_CODE, str(pid_path), str(signal_path)),
            ),
        )
    )


def _analysis_target(value: AnalysisTarget) -> ExecutionTarget:
    return build_target(
        "analysis",
        Path(value.worktree),
        runtime_mounts=(),
        allowed_programs=frozenset({sys.executable}),
    )


async def _published_pid(path: Path) -> int:
    loop = asyncio.get_running_loop()
    started = loop.time()
    while loop.time() - started < 4:
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text.isdigit():
                return int(text)
        await asyncio.sleep(0.01)
    raise AssertionError("timed-out child did not publish its pid")


def _running(pid: int) -> bool:
    if _reaped(pid):
        return False
    stat = Path(f"/proc/{pid}/stat")
    if not stat.is_file():
        return False
    state = stat.read_text(encoding="utf-8").rpartition(") ")[2].split(" ", 1)[0]
    return state != "Z"


def _reaped(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _session(root: Path) -> WorkSession:
    return WorkSession(
        session_id="ses-b04",
        project_id=_PROJECT,
        title="B04",
        worktree_path=str(root),
    )


def _database(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "project"
    root.mkdir()
    return root, root / "state.db"


def _runtime_dir(tmp_path: Path) -> Path:
    shared_memory = Path("/dev/shm")
    if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
        return Path(tempfile.mkdtemp(prefix="aconsole-b04-", dir=shared_memory))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    return runtime


def _scalar(resources: ProjectResources, sql: str) -> int:
    with resources.read_pool.connection() as connection:
        cursor = connection.execute(sql)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], int):
        raise AssertionError(f"expected one integer from {sql!r}")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__: list[str] = []
