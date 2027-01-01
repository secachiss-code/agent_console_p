"""A private copy of the project in which one fix is made and checked.

The copy holds the files of the index. What changed in it is found by
comparing with the bytes that were copied; ``fix_patch`` takes it back to the
project only when the project's files still have exactly those bytes.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import shutil
import stat
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import final

from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from infrastructure.extensions.fix_patch import encode_patch
from infrastructure.index.project_root import ProjectRoot

_MAX_DIFF = 256 * 1024
_SKIPPED = frozenset({".git", ".claude", ".codex", ".opencode", "__pycache__", "node_modules"})


@final
class WorkCopy:
    """``paths`` are copied from ``root``; files that cannot be read are left out.

    ``folder``: a stable place for the copy (one per batch); whatever an earlier
    attempt left there is removed first, so every attempt starts from the project."""

    def __init__(self, root: Path, paths: Iterable[str], folder: Path | None = None) -> None:
        self.root = root
        if folder is None:
            self.folder = Path(tempfile.mkdtemp(prefix="aconsole-fix-"))
        else:
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True, mode=0o700)
            self.folder = folder
        self._before: dict[str, bytes] = {}
        project = ProjectRoot(root)
        for path in paths:
            try:
                with open(project.open(path), "rb") as stream:
                    data = stream.read()
                    mode = os.fstat(stream.fileno()).st_mode
            except OSError:
                continue
            copy = self.folder / path
            copy.parent.mkdir(parents=True, exist_ok=True)
            _ = copy.write_bytes(data)
            copy.chmod(stat.S_IMODE(mode))
            self._before[path] = data

    def close(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def write(self, edits: Iterable[tuple[str, str]]) -> None:
        for path, text in edits:
            _ = (self.folder / path).write_text(text, "utf-8")

    def records(self) -> dict[str, FileRecord]:
        """The copy as an inventory: every copied or newly made file, by path."""
        found: dict[str, FileRecord] = {}
        for path in sorted({*self._before, *self._new()}):
            try:
                data = (self.folder / path).read_bytes()
            except OSError:
                continue
            found[path] = FileRecord(path, hashlib.sha256(data).hexdigest(), len(data),
                                     FileState.PARSED)
        return found

    def changes(self) -> dict[str, bytes | None]:
        """Changed and new files with their bytes; ``None`` marks a removed file."""
        changed: dict[str, bytes | None] = {}
        for path, before in self._before.items():
            target = self.folder / path
            now = target.read_bytes() if target.is_file() and not target.is_symlink() else None
            if now != before:
                changed[path] = now
        for path in self._new():
            changed[path] = (self.folder / path).read_bytes()
        return changed

    def made(self, path: str) -> bool:
        """The agent created this file: the project had no such one."""
        return path not in self._before

    def diff(self, changes: dict[str, bytes | None]) -> str:
        parts: list[str] = []
        for path, now in sorted(changes.items()):
            old = self._before.get(path, b"").decode("utf-8", "replace").splitlines(True)
            new = (now or b"").decode("utf-8", "replace").splitlines(True)
            parts.extend(difflib.unified_diff(old, new, f"a/{path}", f"b/{path}"))
        text = "".join(parts)
        return text if len(text) <= _MAX_DIFF else text[:_MAX_DIFF] + "\n… (diff cut)\n"

    def patch(self, changes: dict[str, bytes | None]) -> bytes:
        """The changes with the hashes of the bytes they were made on, for ``apply_patch``."""
        return encode_patch({path: (self._before.get(path), now)
                             for path, now in changes.items()})

    def _new(self) -> list[str]:
        found: list[str] = []
        for folder, names, files in os.walk(self.folder):
            names[:] = [name for name in names if name not in _SKIPPED]
            for name in files:
                found_at = Path(folder) / name
                path = found_at.relative_to(self.folder).as_posix()
                # A link could bring the content of a file outside the copy.
                if path not in self._before and not found_at.is_symlink() \
                        and found_at.is_file():
                    found.append(path)
        return found
