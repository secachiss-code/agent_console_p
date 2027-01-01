"""Changes of one fix, saved with the hash of every file they were made on."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import msgspec

from infrastructure.index.project_root import ProjectRoot

_DECODER = msgspec.json.Decoder(dict[str, tuple[str | None, str | None]])


def encode_patch(changes: dict[str, tuple[bytes | None, bytes | None]]) -> bytes:
    """``changes``: path → (bytes before, bytes after); ``None`` is a missing file."""
    return msgspec.json.encode({
        path: (None if before is None else hashlib.sha256(before).hexdigest(),
               None if after is None else base64.b64encode(after).decode())
        for path, (before, after) in changes.items()})


def patch_paths(raw: bytes) -> tuple[str, ...]:
    return tuple(sorted(_DECODER.decode(raw)))


@dataclass(frozen=True, slots=True)
class Applied:
    """``state``: applied, conflict (a file moved on; nothing written), failed (nothing
    written) or partial (some files were written and could not be put back)."""

    state: str
    reason: str = ""
    written: tuple[str, ...] = ()


def apply_patch(root: Path, raw: bytes) -> str:
    """Write the changes into ``root``; the answer is empty, or why it was not done."""
    return apply_changes(root, raw).reason


def apply_changes(root: Path, raw: bytes) -> Applied:
    """Check every file, prepare every new version, then swap them in.

    A failure while swapping puts back the files already swapped, from the
    bytes read before; only when that fails too is the result ``partial``."""
    changes = _DECODER.decode(raw)
    project = ProjectRoot(root)
    old: dict[str, tuple[bytes, int] | None] = {}
    try:
        for path, (before, _) in changes.items():
            old[path] = found = _current(project, path)
            if (None if found is None else hashlib.sha256(found[0]).hexdigest()) != before:
                return Applied("conflict", f"{path} changed in the project since the fix was made")
    except OSError as error:
        return Applied("failed", f"Could not read the project: {error}")
    staged: dict[str, str] = {}
    try:
        for path, (_, after) in changes.items():
            if after is not None:
                was = old[path]
                staged[path] = _stage(project, path, base64.b64decode(after),
                                      None if was is None else was[1])
    except OSError as error:
        _discard(project, staged.values())
        return Applied("failed", f"Could not prepare the change: {error}")
    written: list[str] = []
    try:
        for path in changes:
            if path in staged:
                project.rename(staged[path], PurePosixPath(path).name)
            else:
                project.remove(path)
            written.append(path)
    except OSError as error:
        _discard(project, staged.values())
        if _restore(project, written, old):
            return Applied("failed", f"Could not write the change, put back: {error}")
        return Applied("partial", f"Written only in part: {error}", tuple(written))
    return Applied("applied", "", tuple(written))


def _current(project: ProjectRoot, path: str) -> tuple[bytes, int] | None:
    """The bytes and the mode, or ``None`` when there is no such file. A link, a folder or
    a file that cannot be read is an error: it must not pass for a missing one."""
    try:
        with open(project.open(path), "rb") as stream:
            return stream.read(), stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
    except FileNotFoundError:
        return None


def _stage(project: ProjectRoot, path: str, data: bytes, mode: int | None) -> str:
    target = PurePosixPath(path)
    temporary = target.with_name(f".{target.name}.aconsole-fix").as_posix()
    project.remove(temporary)
    project.create(temporary, data, mode)
    return temporary


def _discard(project: ProjectRoot, staged: Iterable[str]) -> None:
    for temporary in staged:
        with contextlib.suppress(OSError):
            project.remove(temporary)


def _restore(project: ProjectRoot, written: list[str],
             old: dict[str, tuple[bytes, int] | None]) -> bool:
    try:
        for path in written:
            before = old[path]
            if before is None:
                project.remove(path)
            else:
                project.rename(_stage(project, path, *before), PurePosixPath(path).name)
    except OSError:
        return False
    return True
