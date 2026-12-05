"""Apply an integration through one trusted target-ref compare-and-swap.

The S08 preview names the exact source commit and the target commit it was
computed against. This boundary re-reads those commits through the trusted Git
runner and then calls ``update-ref <target> <source> <expected-target>``. Git
itself refuses the update when the target no longer names the previewed
commit, so a writer that wins the race cannot be overwritten by a stale
preview. No worktree file, index entry, or source ref is touched here.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import final

from application.use_cases.integrate_session import IntegrationOids
from infrastructure.git.trusted_git_config import ref
from infrastructure.git.trusted_git_result import require_oid
from infrastructure.git.trusted_git_runner import TrustedGitRunner

type RunnerFactory = Callable[[Path], TrustedGitRunner]


@final
class IntegrationSessionWriter:
    """Read both integration OIDs and move the target only with a CAS."""

    def __init__(self, runners: RunnerFactory = TrustedGitRunner) -> None:
        self._runners: RunnerFactory = runners

    async def read_oids(
        self,
        worktree: Path,
        target_ref: str,
    ) -> IntegrationOids:
        """Return the current session HEAD and target ref commits."""
        runner = self._runners(Path(worktree))
        source_oid = await runner.resolve_commit("HEAD")
        target_oid = await runner.resolve_commit(target_ref)
        return IntegrationOids(source_oid, target_oid)

    async def compare_and_swap(
        self,
        worktree: Path,
        target_ref: str,
        source_oid: str,
        expected_target_oid: str,
    ) -> bool:
        """Move ``target_ref`` only when it still names the previewed commit."""
        runner = self._runners(Path(worktree))
        safe_ref = ref(target_ref)
        new_oid = require_oid(source_oid)
        old_oid = require_oid(expected_target_oid)
        result = await runner.run(
            "update-ref",
            (safe_ref, new_oid, old_oid),
            check=False,
        )
        return result.returncode == 0


TrustedIntegrationSessionWriter = IntegrationSessionWriter

__all__ = [
    "IntegrationSessionWriter",
    "RunnerFactory",
    "TrustedIntegrationSessionWriter",
]
