"""Materialize a commit in a private repository with a shared deadline."""

import asyncio
import tempfile
from pathlib import Path

from infrastructure.git.worktree_git import fail_git, require_oid
from infrastructure.runtime.process_wait import collect_process

_GIT = Path("/usr/bin/git")


class VerificationGit:
    def __init__(self, binary: Path = _GIT) -> None:
        if not binary.is_absolute():
            raise ValueError("Git path must be absolute")
        self._binary: Path = binary

    async def checkout(
        self,
        repo: Path,
        oid: str,
        scratch: Path,
        *,
        deadline: float,
    ) -> tuple[str, Path]:
        if oid != oid.strip():
            fail_git("Verification requires an exact commit OID")
        oid = require_oid(oid)
        if await self._run(repo, ("cat-file", "-t", oid), deadline) != "commit":
            fail_git("Requested object is not a commit")
        object_format = await self._run(repo, ("rev-parse", "--show-object-format"), deadline)
        if object_format not in {"sha1", "sha256"}:
            fail_git("Unsupported Git object format")

        checkout = scratch / "checkout"
        template = scratch / "template"
        template.mkdir()
        _ = await self._run(
            scratch,
            (
                "init",
                f"--object-format={object_format}",
                f"--template={template}",
                str(checkout),
            ),
            deadline,
        )
        pack = checkout / ".git" / "objects" / "pack" / "pack"
        _ = await self._run(repo, ("pack-objects", "--revs", str(pack)), deadline, oid + "\n")
        _ = await self._run(
            checkout, ("checkout", "--detach", "--no-recurse-submodules", oid), deadline
        )
        observed = require_oid(
            await self._run(checkout, ("rev-parse", "--verify", "HEAD"), deadline)
        )
        if observed != oid:
            fail_git("Checkout HEAD does not match the requested OID")
        return observed, checkout

    async def _run(
        self,
        root: Path,
        argv: tuple[str, ...],
        deadline: float,
        input_text: str = "",
    ) -> str:
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        env = {
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
        }
        with tempfile.TemporaryFile() as supplied:
            _ = supplied.write(input_text.encode("ascii"))
            _ = supplied.seek(0)
            task = asyncio.create_task(
                asyncio.create_subprocess_exec(
                    str(self._binary),
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "gc.auto=0",
                    *argv,
                    cwd=root,
                    env=env,
                    stdin=supplied,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
            )
            try:
                process = await asyncio.shield(task)
            except asyncio.CancelledError:
                from infrastructure.runtime.process_wait import terminate_and_reap

                await terminate_and_reap(await task)
                raise
            result = await collect_process(process, deadline=deadline, cap=65536)
        if result.timed_out:
            raise TimeoutError
        if result.exit_code != 0:
            fail_git(f"Verification Git command failed: {argv[0]}")
        return result.stdout.decode("ascii").strip()
