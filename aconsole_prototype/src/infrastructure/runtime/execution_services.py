"""Compose the isolated execution entry points from the deployment profile."""

from collections.abc import Callable
from pathlib import Path

from application.interfaces.outbound.analysis_target import AnalysisTarget
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_session import PtySession
from infrastructure.quality.analysis_profile_runner import AnalysisProfileRunner
from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.isolated_launcher import IsolatedLauncher
from infrastructure.runtime.runtime_profile import RuntimeProfile
from infrastructure.security.independent_gate_verifier import IndependentGateVerifier
from infrastructure.security.verifier_profile_runner import IsolatedVerifierProfileRunner


class ExecutionServices:
    def __init__(self, profile: RuntimeProfile) -> None:
        self._profile: RuntimeProfile = profile
        self._launcher: IsolatedLauncher = profile.launcher()

    def agent(
        self, worktree: Path, argv: tuple[str, ...], on_output: Callable[[bytes], None], *,
        deadline: float, env: tuple[tuple[str, str], ...] = (),
    ) -> PtySession:
        target = self._profile.target("agent", worktree, env=env)
        return PtySession(IsolatedPtyLaunch(self._launcher, target, argv, deadline), on_output)

    def analysis(self) -> AnalysisProfileRunner:
        def target(value: AnalysisTarget) -> ExecutionTarget:
            return self._profile.target("analysis", Path(value.worktree))

        return AnalysisProfileRunner(self._launcher, target)

    def verifier(self, repo: Path, *, scratch: Path | None = None) -> IndependentGateVerifier:
        def target(value: Path) -> ExecutionTarget:
            return self._profile.target("verifier", value)

        return IndependentGateVerifier(
            repo, targets=target, runner=IsolatedVerifierProfileRunner(self._launcher),
            scratch=scratch,
        )
