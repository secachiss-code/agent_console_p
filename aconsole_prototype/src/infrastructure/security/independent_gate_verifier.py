"""Check an exact commit in an independently mounted verifier target."""

import asyncio
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from application.interfaces.outbound.ci_profile_runner_protocol import VerifiedCiProfile
from infrastructure.git.verification_git import VerificationGit
from infrastructure.git.worktree_git import fail_git, require_oid
from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.process_wait import ProcessResult

type GateVerdict = Literal["passed", "failed", "timeout"]


@dataclass(frozen=True, slots=True)
class _GateRunResult:
    requested_oid: str
    verified_oid: str | None
    verdict: GateVerdict
    exit_code: int
    log: str


class _VerifierProfileRunner(Protocol):
    async def run(
        self, profile: VerifiedCiProfile, target: ExecutionTarget, *, deadline: float,
    ) -> ProcessResult: ...


GateRunResult = _GateRunResult
VerifierProfileRunner = _VerifierProfileRunner


class IndependentGateVerifier:
    def __init__(
        self, repo: Path, *, targets: Callable[[Path], ExecutionTarget],
        runner: VerifierProfileRunner, git: VerificationGit | None = None,
        scratch: Path | None = None,
    ) -> None:
        self._repo: Path = repo.resolve()
        self._targets: Callable[[Path], ExecutionTarget] = targets
        self._runner: VerifierProfileRunner = runner
        self._git: VerificationGit = git if git is not None else VerificationGit()
        self._scratch: Path | None = scratch

    async def verify(
        self, profile: VerifiedCiProfile, *, checkout_oid: str, deadline: float,
    ) -> GateRunResult:
        if checkout_oid != checkout_oid.strip():
            fail_git("Verification requires an exact commit OID")
        requested = require_oid(checkout_oid)
        verified: str | None = None
        with tempfile.TemporaryDirectory(prefix="aconsole-verifier-", dir=self._scratch) as work:
            try:
                async with asyncio.timeout_at(deadline):
                    verified, checkout = await self._git.checkout(
                        self._repo, requested, Path(work), deadline=deadline,
                    )
                    target = self._targets(checkout)
                    if target.kind != "verifier" or target.worktree != checkout.resolve():
                        fail_git("Verifier target does not match the independent checkout")
                    result = await self._runner.run(profile, target, deadline=deadline)
            except TimeoutError:
                return GateRunResult(requested, verified, "timeout", 124, "deadline exceeded")
            if result.timed_out:
                return GateRunResult(requested, verified, "timeout", 124, "deadline exceeded")
            code = result.exit_code if result.exit_code is not None else 1
            verdict: GateVerdict = "passed" if code == 0 else "failed"
            log = (result.stdout or result.stderr).decode("utf-8", "replace")
            return GateRunResult(requested, verified, verdict, code, log)
