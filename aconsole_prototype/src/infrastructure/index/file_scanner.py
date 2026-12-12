"""Return source files whose content differs from the previous inventory.

``scan`` walks the project root once, hashes every supported source file, and
compares the SHA-256 digest with the stamp that the previous scan left in the
index. The result names only the files a parser must read again and the paths
the index must drop. An unchanged file is absent from both tuples.

Paths are canonical, project-relative POSIX strings. ``.git``, ``.venv``, and
``node_modules`` are not entered. Symbolic links are not followed: a link to a
directory is pruned, and a linked file is skipped even when it points back
inside the root, so a parser never receives a path that resolves outside the
project. Any walk or read error aborts the whole scan instead of returning a
partial inventory; the caller keeps the previous index because no delta is
returned for an incomplete traversal.

``broad`` is the inventory of the Index panel: documents, configuration and
other text next to the parsed languages, without build output, secrets and
files over 1 MiB. Agents change the tree while it is read, so a file that
vanished or cannot be read is left out there instead of failing the scan.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.policies.approval_paths import is_secret

SUPPORTED_SUFFIXES: frozenset[str] = frozenset({".py", ".cs", ".rs", ".ts", ".tsx"})
EXCLUDED_DIRECTORIES: frozenset[str] = frozenset({".git", ".venv", "node_modules"})
TEXT_LANGUAGES: dict[str, str] = {
    ".md": "markdown", ".txt": "text", ".rst": "text", ".json": "json", ".toml": "toml",
    ".yaml": "yaml", ".yml": "yaml", ".ini": "config", ".cfg": "config", ".xml": "xml",
    ".html": "html", ".css": "css", ".scss": "css", ".js": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".jsx": "javascript", ".vue": "vue", ".svelte": "svelte",
    ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".sql": "sql", ".go": "go",
    ".java": "java", ".kt": "kotlin", ".swift": "swift", ".c": "c", ".h": "c", ".cpp": "c++",
    ".hpp": "c++", ".cc": "c++", ".rb": "ruby", ".php": "php", ".lua": "lua", ".dart": "dart",
    ".pyi": "python", ".tsv": "table", ".csv": "table", ".proto": "protobuf",
}
_BROAD_EXCLUDED = EXCLUDED_DIRECTORIES | {
    ".aconsole", "__pycache__", "venv", "env", "dist", "build", "target", "bin", "obj", "vendor",
    ".next", ".nuxt", ".idea", ".vs", ".ruff_cache", ".pytest_cache", ".mypy_cache", ".hypothesis",
    ".import_linter_cache", ".vite", ".cache", "coverage", "test-results"}
_MAX_TEXT = 1 << 20

_CHUNK_SIZE = 1 << 20
_IO_ERROR_KIND = "scan_io_error"
_INVALID_ROOT_KIND = "invalid_root"


@dataclass(frozen=True, slots=True)
class FileStamp:
    """Identity of one source file as it was seen by a completed scan."""

    path: str
    digest: str
    size: int


@dataclass(frozen=True, slots=True)
class ScanDelta:
    """Files to parse again and indexed paths to remove."""

    updated: tuple[FileStamp, ...]
    removed: tuple[str, ...]


def scan(root: Path, previous: Mapping[str, FileStamp], *, broad: bool = False) -> ScanDelta:
    """Return the deterministic change set between ``root`` and ``previous``."""
    base = _base(root)
    current = _broad_inventory(base) if broad else _inventory(base)
    updated = tuple(
        current[path]
        for path in sorted(current)
        if path not in previous or previous[path].digest != current[path].digest
    )
    removed = tuple(sorted(path for path in previous if path not in current))
    return ScanDelta(updated=updated, removed=removed)


def _base(root: Path) -> Path:
    try:
        base = root.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        _invalid_root(root, error)
    try:
        directory = base.is_dir()
    except OSError as error:
        _invalid_root(root, error)
    if not directory:
        _invalid_root(root, None)
    return base


def _inventory(base: Path) -> dict[str, FileStamp]:
    found: dict[str, FileStamp] = {}
    for directory, dirnames, filenames in os.walk(
        base,
        topdown=True,
        onerror=_walk_error,
        followlinks=False,
    ):
        dirnames[:] = sorted(name for name in dirnames if not _skip_directory(directory, name))
        for name in sorted(filenames):
            if Path(name).suffix not in SUPPORTED_SUFFIXES:
                continue
            path = Path(directory, name)
            if path.is_symlink():
                continue
            relative = path.relative_to(base).as_posix()
            found[relative] = _stamp(path, relative)
    return found


def _broad_inventory(base: Path) -> dict[str, FileStamp]:
    found: dict[str, FileStamp] = {}
    for directory, dirnames, filenames in os.walk(base, topdown=True, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in _BROAD_EXCLUDED
                             and not Path(directory, name).is_symlink())
        for name in sorted(filenames):
            path, suffix = Path(directory, name), Path(name).suffix.lower()
            relative = path.relative_to(base).as_posix()
            if (suffix not in SUPPORTED_SUFFIXES and suffix not in TEXT_LANGUAGES) \
                    or is_secret(relative) or path.is_symlink():
                continue
            try:
                if path.stat().st_size > _MAX_TEXT:
                    continue
                found[relative] = _stamp(path, relative)
            except (OSError, AconsoleError):
                continue
    return found


def _skip_directory(directory: str, name: str) -> bool:
    if name in EXCLUDED_DIRECTORIES:
        return True
    return Path(directory, name).is_symlink()


def _stamp(path: Path, relative: str) -> FileStamp:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as stream:
            while True:
                chunk = stream.read(_CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
    except OSError as error:
        _io_error(relative, "read", error)
    return FileStamp(path=relative, digest=digest.hexdigest(), size=size)


def _walk_error(error: OSError) -> NoReturn:
    _io_error("", "walk", error)


def _io_error(relative: str, action: str, error: OSError) -> NoReturn:
    target = relative or "the project tree"
    reason = error.strerror or str(error)
    raise AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message=f"Code index scan could not {action} {target}: {reason}",
        retryable=True,
        hint="Retry the scan; the previous index was left unchanged",
        details={
            "kind": _IO_ERROR_KIND,
            "path": relative,
            "action": action,
            "errno": error.errno,
        },
    ) from error


def _invalid_root(root: Path, cause: BaseException | None) -> NoReturn:
    error = AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"Code index root '{root}' is not a readable directory",
        hint="Pass the existing project directory as the scan root",
        details={"kind": _INVALID_ROOT_KIND, "root": str(root)},
    )
    if cause is None:
        raise error
    raise error from cause
