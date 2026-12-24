"""Immutable command, ref, binary, and environment policy for trusted Git."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from infrastructure.git.trusted_git_result import fail

_GIT: Final[Path] = Path("/usr/bin/git")
_ALLOWED: Final[frozenset[str]] = frozenset(
    {
        "add",
        "cat-file",
        "commit-tree",
        "diff",
        "for-each-ref",
        "grep",
        "hash-object",
        "log",
        "ls-files",
        "ls-tree",
        "merge-base",
        "read-tree",
        "rev-parse",
        "show",
        "update-index",
        "update-ref",
        "write-tree",
    }
)
CONFIG: Final[tuple[str, ...]] = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=",
    "core.sshCommand=",
    "diff.external=",
    "diff.noprefix=false",
    "diff.mnemonicPrefix=false",
    "protocol.ext.allow=never",
    "filter.lfs.clean=",
    "filter.lfs.smudge=",
    "filter.lfs.process=",
    "commit.gpgSign=false",
    "gc.auto=0",
)
_FORBIDDEN_ARGS: Final[frozenset[str]] = frozenset(
    {
        "-c",
        "--config",
        "--exec",
        "--ext-diff",
        "--git-dir",
        "--namespace",
        "--no-index",
        "--open-files-in-pager",
        "--output",
        "--paginate",
        "--receive-pack",
        "--super-prefix",
        "--textconv",
        "--upload-pack",
        "--work-tree",
    }
)
_FORBIDDEN_PREFIXES: Final[tuple[str, ...]] = (
    "-c",
    "--config=",
    "--exec=",
    "--git-dir=",
    "--namespace=",
    "--output=",
    "--open-files-in-pager=",
    "--receive-pack=",
    "--super-prefix=",
    "--upload-pack=",
    "--work-tree=",
)
_FORBIDDEN_ENV: Final[frozenset[str]] = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_SYSTEM",
        "GIT_DIR",
        "GIT_EDITOR",
        "GIT_EXTERNAL_DIFF",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PAGER",
        "GIT_SSH",
        "GIT_SSH_COMMAND",
        "GIT_WORK_TREE",
        "LD_PRELOAD",
        "PATH",
    }
)


def binary(value: Path | str | None) -> Path:
    if value is None:
        candidate = _GIT if _GIT.is_file() else Path(shutil.which("git") or "")
    else:
        candidate = Path(value)
        if not candidate.is_absolute():
            found = shutil.which(str(candidate))
            candidate = Path(found) if found is not None else candidate
    if not candidate.is_absolute() or not candidate.is_file():
        fail("Trusted Git binary is unavailable", ())
    return candidate


def command(subcommand: object, args: Sequence[object]) -> tuple[str, ...]:
    if (
        not isinstance(subcommand, str)
        or not subcommand
        or subcommand.startswith("-")
        or subcommand not in _ALLOWED
    ):
        fail(f"Git command '{subcommand}' is not allowed", ())
    clean: list[str] = []
    for value in args:
        if not isinstance(value, str) or "\x00" in value or "\n" in value:
            fail("Git arguments must be single-line strings", ())
        if value in _FORBIDDEN_ARGS or value.startswith(_FORBIDDEN_PREFIXES):
            fail(f"Git argument '{value}' is not allowed", ())
        clean.append(value)
    return subcommand, *clean


def ref(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024:
        fail("Git ref must be a non-empty string", ())
    if value != value.strip() or value.startswith(("-", "/")) or value.endswith(("/", ".")):
        fail("Git ref is not a safe ref name", ())
    if (
        ".." in value
        or "@{" in value
        or "//" in value
        or "\\" in value
        or any(char in value for char in "\x00\t\n\r ~^:?*[\x7f")
    ):
        fail("Git ref is not a safe ref name", ())
    for part in value.split("/"):
        if not part or part in {".", ".."} or part.endswith(".lock"):
            fail("Git ref is not a safe ref name", ())
    return value


def environment(custom_env: Mapping[str, str] | None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in _FORBIDDEN_ENV and not key.startswith(("GIT_CONFIG", "GIT_DIR", "GIT_WORK"))
    }
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "cat",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "LC_ALL": "C",
        }
    )
    if custom_env is None:
        return env
    for key, value in custom_env.items():
        if (
            key in _FORBIDDEN_ENV
            or key.startswith(("GIT_CONFIG", "GIT_DIR", "GIT_WORK"))
            or "\x00" in key
            or "\x00" in value
        ):
            fail(f"Git environment variable '{key}' is not allowed", ())
        env[key] = value
    return env


__all__ = ["CONFIG", "binary", "command", "environment", "ref"]
