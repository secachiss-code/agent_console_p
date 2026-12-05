"""Run allowlisted Git plumbing with an immutable trusted configuration.

The runner never lets the parent process supply ``GIT_DIR``, ``GIT_WORK_TREE``,
or an extra configuration file. Every command starts from a minimal
environment, disables repository hooks, fsmonitor, external diff drivers, LFS
filters, and protocol extensions, and rejects commands or arguments that could
reintroduce one of those channels. The worktree is the only cwd; a dedicated
index may be supplied through ``GIT_INDEX_FILE`` for checkpoint-style writes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from infrastructure.git.trusted_git_config import (
    CONFIG,
    command,
    environment,
    ref,
)
from infrastructure.git.trusted_git_config import (
    binary as trusted_binary,
)
from infrastructure.git.trusted_git_result import GitResult, fail, require_oid

_TIMEOUT: Final[float] = 120.0


class TrustedGitRunner:
    """Run one allowlisted Git command from a trusted cwd and environment."""

    def __init__(
        self,
        workspace_path: Path,
        *,
        binary: Path | str | None = None,
        timeout: float = _TIMEOUT,
    ) -> None:
        self._workspace: Path = Path(workspace_path).resolve()
        self._binary: Path = trusted_binary(binary)
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._timeout: float = float(timeout)

    @property
    def workspace(self) -> Path:
        return self._workspace

    async def execute(
        self,
        subcommand: str,
        args: Sequence[str] = (),
        custom_env: Mapping[str, str] | None = None,
        stdin_payload: bytes | None = None,
        *,
        check: bool = True,
    ) -> str:
        """Run one command and return stripped UTF-8 stdout."""
        result = await self.run(
            subcommand,
            args,
            custom_env,
            stdin_payload,
            check=check,
        )
        return result.text.strip()

    async def run(
        self,
        subcommand: str,
        args: Sequence[str] = (),
        custom_env: Mapping[str, str] | None = None,
        stdin_payload: bytes | None = None,
        *,
        check: bool = True,
    ) -> GitResult:
        """Run one command and keep raw stdout for exact diff comparisons."""
        clean = command(subcommand, args)
        argv = (
            str(self._binary),
            *(flag for item in CONFIG for flag in ("-c", item)),
            *clean,
        )
        env = environment(custom_env)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(self._workspace),
                env=env,
                stdin=(
                    asyncio.subprocess.PIPE
                    if stdin_payload is not None
                    else asyncio.subprocess.DEVNULL
                ),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except (OSError, ValueError) as error:
            fail(f"Git could not be started: {error}", argv)
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(input=stdin_payload),
                timeout=self._timeout,
            )
        except TimeoutError:
            process.kill()
            _ = await process.wait()
            fail("Git command timed out", argv)
        except asyncio.CancelledError:
            process.kill()
            _ = await process.wait()
            raise
        returncode = process.returncode
        if returncode is None:
            fail("Git command ended without a return code", argv)
        result = GitResult(argv, returncode, stdout, stderr)
        if check and returncode != 0:
            detail = stderr.decode("utf-8", "replace").strip()
            fail(
                f"Git {clean[0]} failed ({returncode}): {detail[:400]}",
                argv,
            )
        return result

    async def resolve_commit(self, target: str) -> str:
        """Resolve one safe ref to the exact commit OID it currently names."""
        expression = f"{ref(target)}^{{commit}}"
        text = await self.execute(
            "rev-parse",
            ("--verify", "--end-of-options", expression),
        )
        return require_oid(text)

    async def diff(self, source_oid: str, target_oid: str) -> str:
        """Return the exact unified diff between two commit OIDs."""
        source = require_oid(source_oid)
        target = require_oid(target_oid)
        result = await self.run(
            "diff",
            (
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                source,
                target,
                "--",
            ),
        )
        return result.text


__all__ = ["GitResult", "TrustedGitRunner", "require_oid"]
