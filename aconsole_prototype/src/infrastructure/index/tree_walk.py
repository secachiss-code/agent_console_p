"""List the files of a project with the metadata that shows a change.

The walk reads no contents, so it can run every two seconds. Secrets, build
output and symbolic links stay out of the inventory. A folder that cannot be
listed and a file over 1 MiB are listed with their state: they make the
coverage of the project incomplete, and the reader must be able to see that.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from domain.analysis.analysis_enums import FileState
from domain.policies.approval_paths import is_secret
from infrastructure.index.file_scanner import (
    EXCLUDED_DIRECTORIES,
    SUPPORTED_SUFFIXES,
    TEXT_LANGUAGES,
)
from infrastructure.index.language_detect import known_name

_EXCLUDED = EXCLUDED_DIRECTORIES | {
    ".aconsole", "__pycache__", "venv", "env", "dist", "build", "target", "bin", "obj", "vendor",
    ".next", ".nuxt", ".idea", ".vs", ".ruff_cache", ".pytest_cache", ".mypy_cache", ".hypothesis",
    ".import_linter_cache", ".vite", ".cache", "coverage", "test-results"}
MAX_TEXT = 1 << 20
NO_SKIP: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """Metadata of one file; ``problem`` is set when its contents will not be read."""

    size: int
    mtime_ns: int
    ctime_ns: int
    inode: int
    problem: FileState | None = None


def walk_tree(root: Path, skip: frozenset[str] = NO_SKIP) -> dict[str, TreeEntry]:
    """``skip`` holds folders, relative to ``root``, that belong to AConsole itself."""
    base = root.resolve(strict=True)
    if not base.is_dir():
        raise NotADirectoryError(f"The project folder {root} is not a directory")
    found: dict[str, TreeEntry] = {}

    def unlisted(error: OSError) -> None:
        name: object = error.filename  # pyright: ignore[reportAny]
        folder = Path(str(name))
        if folder == base:
            raise error
        if folder.exists():
            found[folder.relative_to(base).as_posix()] = TreeEntry(
                0, 0, 0, 0, FileState.UNREADABLE)

    for directory, folders, names in os.walk(base, onerror=unlisted, followlinks=False):
        here = Path(directory)
        folders[:] = sorted(name for name in folders
                            if name not in _EXCLUDED and not (here / name).is_symlink()
                            and not (skip and (here / name).relative_to(base).as_posix() in skip))
        for name in names:
            suffix = Path(name).suffix
            path = here / name
            if suffix not in SUPPORTED_SUFFIXES and suffix.lower() not in TEXT_LANGUAGES \
                    and not known_name(name) and not (not suffix and _script(path)):
                continue
            relative = path.relative_to(base).as_posix()
            if is_secret(relative):
                continue
            entry = _entry(path)
            if entry is not None:
                found[relative] = entry
    return found


def _script(path: Path) -> bool:
    """An executable file without an extension: its shebang names the language."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not info.st_mode & stat.S_IXUSR:
            return False
        with path.open("rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return False


def _entry(path: Path) -> TreeEntry | None:
    """``None`` for a link, a special file, or a file that has just vanished."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return TreeEntry(0, 0, 0, 0, FileState.UNREADABLE)
    if not stat.S_ISREG(info.st_mode):
        return None
    problem = FileState.TOO_LARGE if info.st_size > MAX_TEXT else None
    return TreeEntry(info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, problem)
