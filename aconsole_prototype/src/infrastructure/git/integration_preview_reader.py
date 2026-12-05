"""Capture integration OIDs and a diff through the trusted Git runner."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import final

from application.use_cases.preview_integration_dto import IntegrationSnapshot
from infrastructure.git.trusted_git_runner import TrustedGitRunner

type RunnerFactory = Callable[[Path], TrustedGitRunner]


@final
class IntegrationPreviewReader:
    """Resolve the session HEAD and expected target ref, then diff those commits."""

    def __init__(self, runners: RunnerFactory = TrustedGitRunner) -> None:
        self._runners: RunnerFactory = runners

    async def capture(self, worktree: Path, target_ref: str) -> IntegrationSnapshot:
        """Return both exact commit OIDs and the diff between them."""
        runner = self._runners(Path(worktree))
        source_oid = await runner.resolve_commit("HEAD")
        target_oid = await runner.resolve_commit(target_ref)
        diff = await runner.diff(source_oid, target_oid)
        return IntegrationSnapshot(source_oid, target_oid, diff)


TrustedGitPreviewReader = IntegrationPreviewReader


__all__ = ["IntegrationPreviewReader", "RunnerFactory", "TrustedGitPreviewReader"]
