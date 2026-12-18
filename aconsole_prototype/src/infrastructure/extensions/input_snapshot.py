"""Copy the inputs of one run, keeping only bytes that match the inventory."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable
from pathlib import Path

from domain.analysis.analysis_dto import FileRecord
from infrastructure.index.project_root import ProjectRoot


def copy_inputs(root: Path, records: Iterable[FileRecord], target: Path) -> frozenset[str]:
    """Return the paths that changed since the inventory; they are not in ``target``."""
    changed: set[str] = set()
    project = ProjectRoot(root)
    for record in records:
        try:
            with open(project.open(record.path), "rb") as stream:
                source = stream.read(record.size + 1)
                executable = bool(os.fstat(stream.fileno()).st_mode & stat.S_IXUSR)
        except OSError:
            changed.add(record.path)
            continue
        if hashlib.sha256(source).hexdigest() != record.digest:
            changed.add(record.path)
            continue
        copy = target / record.path
        copy.parent.mkdir(parents=True, exist_ok=True)
        _ = copy.write_bytes(source)
        if executable:
            copy.chmod(0o755)
    return frozenset(changed)


def source_line(snapshot: Path, path: str, line: int, cache: dict[str, list[str]]) -> str:
    if path not in cache:
        try:
            cache[path] = (snapshot / path).read_text("utf-8", "replace").splitlines()
        except OSError:
            cache[path] = []
    lines = cache[path]
    return lines[line - 1] if 0 < line <= len(lines) else ""


def python_environment(root: Path) -> Path | None:
    """``site-packages`` of the project's own virtual environment, if it has one."""
    for name in (".venv", "venv"):
        found = sorted((root / name / "lib").glob("python3*/site-packages"))
        if found and found[-1].is_dir():
            return found[-1].resolve()
    return None
