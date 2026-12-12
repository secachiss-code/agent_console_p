"""Compose the isolated execution entry points from the deployment profile."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from application.interfaces.outbound.analysis_target import AnalysisTarget
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_session import PtySession
from infrastructure.quality.analysis_profile_runner import AnalysisProfileRunner
from infrastructure.runtime.execution_target import ExecutionTarget, MountSpec
from infrastructure.runtime.isolated_launcher import IsolatedLauncher
from infrastructure.runtime.runtime_profile import RuntimeProfile
from infrastructure.security.independent_gate_verifier import IndependentGateVerifier
from infrastructure.security.verifier_profile_runner import IsolatedVerifierProfileRunner


class ExecutionServices:
    def __init__(self, profile: RuntimeProfile) -> None:
        self.profile: RuntimeProfile = profile
        self._launcher: IsolatedLauncher = profile.launcher()

    def agent(
        self, worktree: Path, argv: tuple[str, ...], on_output: Callable[[bytes], None], *,
        deadline: float, env: tuple[tuple[str, str], ...] = (), access: Path | None = None,
    ) -> PtySession:
        target = self.agent_target(worktree, env=env, access=access)
        return PtySession(IsolatedPtyLaunch(self._launcher, target, argv, deadline), on_output)

    def agent_target(
        self, worktree: Path, *, env: tuple[tuple[str, str], ...] = (),
        access: Path | None = None,
    ) -> ExecutionTarget:
        """``access`` is the launch's own door to the project state, seen at /run/aconsole."""
        target = self.profile.target("agent", worktree, env=env)
        if access is not None:
            mount = MountSpec(access, "/run/aconsole", "ro")
            values = dict(target.env)
            values["PATH"] = f"/run/aconsole:{values['PATH']}"
            target = replace(target, bind_mounts=(*target.bind_mounts, mount),
                             env=tuple(sorted(values.items())))
        return target

    def analysis(self) -> AnalysisProfileRunner:
        def target(value: AnalysisTarget) -> ExecutionTarget:
            return self.profile.target("analysis", Path(value.worktree))

        return AnalysisProfileRunner(self._launcher, target)

    def verifier(self, repo: Path, *, scratch: Path | None = None) -> IndependentGateVerifier:
        def target(value: Path) -> ExecutionTarget:
            return self.profile.target("verifier", value)

        return IndependentGateVerifier(
            repo, targets=target, runner=IsolatedVerifierProfileRunner(self._launcher),
            scratch=scratch,
        )
