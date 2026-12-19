"""Allowlisted Git commands for one worktree.

The process environment does not supply ``GIT_DIR``, ``GIT_WORK_TREE``, or
``GIT_INDEX_FILE``. Passing ``index`` sets ``GIT_INDEX_FILE`` for that
command only. Hooks, fsmonitor, and an external diff are disabled.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_ALLOWED = frozenset({
    "add",
    "cat-file",
    "commit-tree",
    "for-each-ref",
    "hash-object",
    "ls-tree",
    "read-tree",
    "rev-parse",
    "update-index",
    "update-ref",
    "write-tree",
})
_CONFIG = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=",
    "core.sshCommand=",
    "diff.external=",
    "protocol.ext.allow=never",
    "filter.lfs.clean=",
    "filter.lfs.smudge=",
    "filter.lfs.process=",
    "commit.gpgSign=false",
    "gc.auto=0",
)


class _Outcome:
    def __init__(self, raw: bytes, returncode: int) -> None:
        self.raw: bytes = raw
        self.stdout: str = raw.decode("utf-8", "replace")
        self.returncode: int = returncode

    @property
    def oid(self) -> str:
        return require_oid(self.stdout)


class WorktreeGit:
    """Run one allowlisted Git command with an explicit worktree cwd."""

    def __init__(self, worktree: Path) -> None:
        self._cwd: Path = worktree

    def run(
        self,
        *args: str,
        index: Path | None = None,
        stdin: bytes | None = None,
        check: bool = True,
    ) -> _Outcome:
        if not args or args[0] not in _ALLOWED:
            fail_git("Git command is not allowed for a shadow checkpoint")
        argv = ["/usr/bin/git", *(flag for item in _CONFIG for flag in ("-c", item)), *args]
        try:
            # Fixed executable and allowlisted subcommand; arguments never pass through a shell.
            completed = subprocess.run(  # noqa: S603
                argv,
                cwd=self._cwd,
                env=_env(index),
                input=b"" if stdin is None else stdin,
                capture_output=True,
                check=False,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            fail_git(f"Git could not be started: {exc}")
        if check and completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", "replace").strip()
            command = " ".join(args)
            fail_git(f"Git {command} failed ({completed.returncode}): {detail[:400]}")
        return _Outcome(completed.stdout, completed.returncode)

    def write_tree(self, *, index_file: Path) -> str:
        return self.run("write-tree", index=index_file).oid


def require_oid(text: str) -> str:
    oid = text.strip()
    if len(oid) not in {40, 64} or any(char not in "0123456789abcdef" for char in oid):
        fail_git("Git returned an unusable object id")
    return oid


def fail_git(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.GIT_COMMAND_FAILED,
        category=ErrorCategory.INFRA,
        message=message,
        hint="The user index and ordinary refs are left unchanged",
    )


def _env(index: Path | None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "AConsole",
        "GIT_AUTHOR_EMAIL": "aconsole@localhost",
        "GIT_COMMITTER_NAME": "AConsole",
        "GIT_COMMITTER_EMAIL": "aconsole@localhost",
    }
    home = os.environ.get("HOME")
    if home:
        env["HOME"] = home
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return env


