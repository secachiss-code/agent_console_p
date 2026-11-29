"""I18: run a verified CI profile in AnalysisTarget."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import os
import signal
import sys
import time
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from application.interfaces.outbound.analysis_target import AnalysisTarget
from application.interfaces.outbound.ci_profile_runner_protocol import (
    ICiProfileRunner,
    VerifiedCiProfile,
)
from application.interfaces.outbound.ports_protocol import ICheckProvider
from application.use_cases.run_ci_profile import RunCiProfile
from domain.quality.ci_profile_report_dto import CiProfileReport, CiRunStatus, CiStageResult
from infrastructure.quality.analysis_profile_runner import AnalysisProfileRunner
from infrastructure.quality.ci_profile import CiProfile, CiProfileParser
from infrastructure.quality.diagnostic_fixtures import DIAGNOSTIC_FIXTURES
from infrastructure.quality.finding_parser import FindingParser
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio

_PORTS = (
    Path(__file__).parents[3]
    / "src"
    / "application"
    / "interfaces"
    / "outbound"
    / "ports_protocol.py"
)
_RUNNER = (
    Path(__file__).parents[3]
    / "src"
    / "application"
    / "interfaces"
    / "outbound"
    / "ci_profile_runner_protocol.py"
)
_LINT_CODE = (
    "import pathlib,sys; sys.stdout.write(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))"
)
_SLEEP_CODE = (
    "import os,signal,sys,time,pathlib; "
    "signal.signal(signal.SIGTERM, lambda s, f: ("
    "pathlib.Path(sys.argv[2]).write_text(str(s), encoding='utf-8'), os._exit(0))); "
    "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8'); "
    "time.sleep(30)"
)
_DEADLINE = 1_800_000_000.25


@dataclass(frozen=True, slots=True)
class _Policy:
    programs: frozenset[str]
    sandboxes: frozenset[str] = frozenset({"bwrap_ro"})

    def allowed_programs(self) -> Collection[str]:
        return self.programs

    def allowed_sandboxes(self) -> Collection[str]:
        return self.sandboxes


class _FakeRunner:
    """Returns tests before lint and a failed profile status."""

    def __init__(self, report: CiProfileReport) -> None:
        self.report: CiProfileReport = report
        self.calls: int = 0
        self.profile: VerifiedCiProfile | None = None
        self.target: AnalysisTarget | None = None
        self.deadline: float | None = None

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


def test_timeout_keeps_lint_and_passes_the_analysis_target() -> None:
    asyncio.run(_keeps_lint())


def test_adapter_reaps_the_timed_out_child(tmp_path: Path) -> None:
    asyncio.run(_reaps_child(tmp_path))


def test_adapter_caps_diagnostic_output(tmp_path: Path) -> None:
    asyncio.run(_caps_output(tmp_path))


def test_profile_port_is_not_the_sync_check_provider() -> None:
    text = _PORTS.read_text(encoding="utf-8")
    assert "def run(self, name: str, argv: tuple[str, ...]) -> int" in text
    assert "def run_profile" not in text
    assert not hasattr(ICheckProvider, "run_profile")
    sync = inspect.signature(ICheckProvider.run).parameters
    assert tuple(sync) == ("self", "name", "argv")
    assert "target" not in sync
    assert "deadline" not in sync
    port = _RUNNER.read_text(encoding="utf-8")
    assert "async def run_profile" in port
    assert "target: AnalysisTarget" in port
    assert "deadline: float" in port
    assert "CiProfileReport" in port
    assert inspect.iscoroutinefunction(ICiProfileRunner.run_profile)
    params = inspect.signature(ICiProfileRunner.run_profile).parameters
    assert params["target"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["deadline"].kind is inspect.Parameter.KEYWORD_ONLY


async def _keeps_lint() -> None:
    sample = next(item for item in DIAGNOSTIC_FIXTURES if item.tool == "ruff")
    finding = FindingParser.parse(sample.document, project_root=sample.project_root)[0]
    lint = CiStageResult(
        "lint",
        CiRunStatus.FAILED,
        1,
        sample.document,
        (finding,),
    )
    tests = CiStageResult("tests", CiRunStatus.TIMED_OUT, None, "", ())
    runner = _FakeRunner(CiProfileReport(CiRunStatus.FAILED, (tests, lint)))
    profile = _profile(
        (
            ("lint", ("ruff", "check", "--output-format", "json", "src")),
            ("tests", ("pytest", "-q")),
        ),
        programs=frozenset({"ruff", "pytest"}),
    )
    target = AnalysisTarget(sample.project_root)
    report = await RunCiProfile(runner).execute(profile, target=target, deadline=_DEADLINE)
    assert runner.calls == 1
    assert runner.profile is profile
    assert runner.target is target
    assert type(runner.target) is AnalysisTarget
    assert runner.deadline == _DEADLINE
    assert report.status is CiRunStatus.TIMED_OUT
    assert report.stages[0] is lint
    assert report.stages[1] is tests
    assert [stage.name for stage in report.stages] == ["lint", "tests"]
    assert report.stages[0].status is CiRunStatus.FAILED
    assert report.stages[0].exit_code == 1
    assert report.stages[0].output == sample.document
    assert report.stages[0].findings == (finding,)
    assert finding.path == "src/app.py"
    assert finding.line_start == 1
    assert report.stages[1].status is CiRunStatus.TIMED_OUT
    assert report.stages[1].exit_code is None
    assert report.stages[1].findings == ()
    assert report.stages[0].status is not report.stages[1].status


async def _reaps_child(tmp_path: Path) -> None:
    root = str(tmp_path)
    document = _ruff_document(root)
    diagnostic = tmp_path / "diagnostic.json"
    _ = diagnostic.write_text(document, encoding="utf-8")
    pid_path = tmp_path / "child.pid"
    signal_path = tmp_path / "child.signal"
    profile = _profile(
        (
            ("lint", (sys.executable, "-c", _LINT_CODE, str(diagnostic))),
            ("tests", (sys.executable, "-c", _SLEEP_CODE, str(pid_path), str(signal_path))),
        ),
        programs=frozenset({sys.executable}),
    )
    started = time.monotonic()
    deadline = asyncio.get_running_loop().time() + 5.0
    task = asyncio.create_task(
        RunCiProfile(_adapter()).execute(
            profile,
            target=AnalysisTarget(root),
            deadline=deadline,
        )
    )
    pid: int | None = None
    try:
        pid = await _published_pid(pid_path)
        assert _running(pid)
        report = await task
        assert _reaped(pid)
        assert signal_path.read_text(encoding="utf-8").strip() == str(signal.SIGTERM)
        assert time.monotonic() - started < 15
        assert [stage.name for stage in report.stages] == ["lint", "tests"]
        assert report.status is CiRunStatus.TIMED_OUT
        assert report.stages[0].status is CiRunStatus.PASSED
        assert report.stages[0].findings == FindingParser.parse(document, project_root=root)
        assert report.stages[0].findings[0].path == "src/app.py"
        assert report.stages[0].findings[0].line_start == 1
        assert report.stages[1].status is CiRunStatus.TIMED_OUT
        assert report.stages[1].exit_code is None
        assert report.stages[1].status is not CiRunStatus.FAILED
        assert report.stages[0].findings
    finally:
        await _cleanup(task, pid)


async def _caps_output(tmp_path: Path) -> None:
    cap = AnalysisProfileRunner.output_cap
    code = f"import sys; sys.stdout.write('x'*{cap + 4096})"
    profile = _profile(
        (("lint", (sys.executable, "-c", code)),),
        programs=frozenset({sys.executable}),
    )
    deadline = asyncio.get_running_loop().time() + 5.0
    report = await _adapter().run_profile(
        profile,
        target=AnalysisTarget(str(tmp_path)),
        deadline=deadline,
    )
    assert report.status is CiRunStatus.PASSED
    assert report.stages[0].status is CiRunStatus.PASSED
    assert report.stages[0].exit_code == 0
    assert report.stages[0].output == "x" * cap
    assert len(report.stages[0].output.encode("utf-8")) <= cap
    assert report.stages[0].findings == ()


def _profile(
    stages: tuple[tuple[str, tuple[str, ...]], ...],
    *,
    programs: frozenset[str],
) -> CiProfile:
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
    return CiProfileParser.parse("\n".join(lines), _Policy(programs))


def _ruff_document(root: str) -> str:
    sample = next(item for item in DIAGNOSTIC_FIXTURES if item.tool == "ruff")
    return sample.document.replace(sample.project_root, root, 1)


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


async def _cleanup(task: asyncio.Task[CiProfileReport], pid: int | None) -> None:
    if not task.done():
        _ = task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            _ = await task
    if pid is None or _reaped(pid):
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    with contextlib.suppress(ChildProcessError):
        _pid, _status = os.waitpid(pid, 0)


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


def _adapter() -> AnalysisProfileRunner:
    def target(value: AnalysisTarget) -> ExecutionTarget:
        return build_target(
            "analysis",
            Path(value.worktree),
            runtime_mounts=(),
            allowed_programs=frozenset({sys.executable}),
        )

    return AnalysisProfileRunner(_LocalLauncher(), target)
