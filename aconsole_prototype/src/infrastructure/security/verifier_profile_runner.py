import asyncio

from application.interfaces.outbound.ci_profile_runner_protocol import VerifiedCiProfile
from infrastructure.quality.analysis_profile_runner import stage_argv
from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.isolated_launcher import ChildLauncher, ChildStdio
from infrastructure.runtime.process_wait import ProcessResult, collect_process


class IsolatedVerifierProfileRunner:
    def __init__(self, launcher: ChildLauncher, output_cap: int = 65536) -> None:
        self._launcher: ChildLauncher = launcher
        self._output_cap: int = output_cap

    async def run(
        self,
        profile: VerifiedCiProfile,
        target: ExecutionTarget,
        *,
        deadline: float,
    ) -> ProcessResult:
        if target.kind != "verifier" or not profile.stages:
            raise ValueError("invalid verifier profile")
        output = bytearray()
        failure = 0
        for stage in profile.stages:
            argv = stage_argv(stage, target, "verifier")
            try:
                process = await self._launcher.launch(
                    target,
                    argv,
                    deadline=deadline,
                    stdio=ChildStdio(
                        asyncio.subprocess.DEVNULL,
                        asyncio.subprocess.PIPE,
                        asyncio.subprocess.PIPE,
                    ),
                )
                result = await collect_process(process, deadline=deadline, cap=self._output_cap)
            except TimeoutError:
                return ProcessResult(None, bytes(output), b"", True)
            chunk = result.stdout or result.stderr
            output.extend(chunk[: max(0, self._output_cap - len(output))])
            if result.timed_out:
                return ProcessResult(None, bytes(output), b"", True)
            if result.exit_code != 0:
                failure = failure or result.exit_code or 1
                if profile.fail_fast:
                    break
        return ProcessResult(failure, bytes(output), b"", False)
