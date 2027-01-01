"""I18: run a verified CI profile in AnalysisTarget."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from tests.acceptance.g8.diagnostic_fixtures import DIAGNOSTIC_FIXTURES

from application.interfaces.outbound.analysis_target import AnalysisTarget
from application.interfaces.outbound.ci_profile_runner_protocol import (
    ICiProfileRunner,
)
from application.interfaces.outbound.ports_protocol import ICheckProvider
from domain.quality.ci_profile_report_dto import CiProfileReport, CiRunStatus
from infrastructure.quality.analysis_profile_runner import AnalysisProfileRunner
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


@dataclass(frozen=True, slots=True)
class _Stage:
    name: str
    argv: tuple[str, ...]
    stack: str = "python"
    sandbox: str = "bwrap_ro"


@dataclass(frozen=True, slots=True)
class _Profile:
    stages: tuple[_Stage, ...]
    version: int = 1
    fail_fast: bool = False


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
    )
    started = time.monotonic()
    deadline = asyncio.get_running_loop().time() + 5.0
    task = asyncio.create_task(
        _adapter().run_profile(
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


def _profile(stages: tuple[tuple[str, tuple[str, ...]], ...]) -> _Profile:
    return _Profile(tuple(_Stage(name, argv) for name, argv in stages))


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
