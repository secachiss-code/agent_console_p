"""Reap the analysis child on the deadline and cap its diagnostic output.

Findings are normalized by the I16 parser. S01 still owns bubblewrap mounts.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import final

from application.interfaces.outbound.analysis_target import AnalysisTarget
from application.interfaces.outbound.ci_profile_runner_protocol import (
    VerifiedCiProfile,
    VerifiedCiStage,
)
from core.errors.aconsole_error import AconsoleError
from domain.quality.actionable_finding import ActionableFinding
from domain.quality.ci_profile_report_dto import (
    CiProfileReport,
    CiRunStatus,
    CiStageResult,
    profile_status,
)
from infrastructure.quality.finding_parser import FindingParser
from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.isolated_launcher import ChildLauncher, ChildStdio
from infrastructure.runtime.process_wait import collect_process


@final
class AnalysisProfileRunner:
    """Run allowlisted argv in the analysis worktree until the deadline."""

    output_cap: int = 65_536

    def __init__(
        self,
        launcher: ChildLauncher,
        targets: Callable[[AnalysisTarget], ExecutionTarget],
    ) -> None:
        self._launcher: ChildLauncher = launcher
        self._targets: Callable[[AnalysisTarget], ExecutionTarget] = targets

    async def run_profile(
        self,
        profile: VerifiedCiProfile,
        *,
        target: AnalysisTarget,
        deadline: float,
    ) -> CiProfileReport:
        """Execute stages in order. Stop early when fail-fast or the deadline hits."""
        execution = self._targets(target)
        root = str(execution.worktree)
        done: list[CiStageResult] = []
        loop = asyncio.get_running_loop()
        for stage in profile.stages:
            if done and profile.fail_fast and done[-1].status is not CiRunStatus.PASSED:
                break
            if loop.time() >= deadline:
                done.append(_stage(stage.name, CiRunStatus.TIMED_OUT, None, "", root))
                break
            done.append(await self._run_one(stage, execution, deadline))
        return CiProfileReport(status=profile_status(done), stages=tuple(done))

    async def _run_one(
        self,
        stage: VerifiedCiStage,
        target: ExecutionTarget,
        deadline: float,
    ) -> CiStageResult:
        root = str(target.worktree)
        argv = stage_argv(stage, target, "analysis")
        try:
            process = await self._launcher.launch(
                target,
                argv,
                stdio=ChildStdio(
                    asyncio.subprocess.DEVNULL,
                    asyncio.subprocess.PIPE,
                    asyncio.subprocess.PIPE,
                ),
                deadline=deadline,
            )
            result = await collect_process(process, deadline=deadline, cap=self.output_cap)
        except TimeoutError:
            return _stage(stage.name, CiRunStatus.TIMED_OUT, None, "", root)
        output = _text(result.stdout, result.stderr, self.output_cap)
        if result.timed_out:
            return _stage(stage.name, CiRunStatus.TIMED_OUT, None, output, root)
        status = CiRunStatus.PASSED if result.exit_code == 0 else CiRunStatus.FAILED
        return _stage(stage.name, status, result.exit_code, output, root)


def stage_argv(
    stage: VerifiedCiStage,
    target: ExecutionTarget,
    kind: str,
) -> tuple[str, ...]:
    if target.kind != kind or stage.sandbox != "bwrap_ro" or not stage.argv:
        raise ValueError("unsupported execution profile")
    command = stage.argv[0]
    matching = tuple(
        path
        for path in target.allowed_programs
        if path == command or ("/" not in command and PurePosixPath(path).name == command)
    )
    if len(matching) != 1:
        raise ValueError("stage executable is unavailable or ambiguous")
    return (matching[0], *stage.argv[1:])


def _text(stdout: bytes, stderr: bytes, cap: int) -> str:
    chosen = stdout if stdout.strip() else stderr
    return _bounded(chosen, cap)


def _bounded(data: bytes, cap: int) -> str:
    text = data[:cap].decode("utf-8", errors="replace")
    while len(text.encode("utf-8")) > cap and text:
        text = text[:-1]
    return text


def _stage(
    name: str,
    status: CiRunStatus,
    exit_code: int | None,
    output: str,
    root: str,
) -> CiStageResult:
    return CiStageResult(
        name=name,
        status=status,
        exit_code=exit_code,
        output=output,
        findings=_findings(output, root),
    )


def _findings(output: str, root: str) -> tuple[ActionableFinding, ...]:
    if output.strip() == "":
        return ()
    try:
        return FindingParser.parse(
            output.replace("/work/", root.rstrip("/") + "/"), project_root=root
        )
    except AconsoleError:
        return ()
