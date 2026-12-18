"""Changes of one fix, saved with the hash of every file they were made on."""

from __future__ import annotations

import base64
import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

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
    for path, (before, _) in changes.items():
        if _digest(project, path) != before:
            return Applied("conflict", f"{path} changed in the project since the fix was made")
    staged: dict[str, Path | None] = {}
    old: dict[str, bytes | None] = {}
    try:
        for path, (before, after) in changes.items():
            target = root / path
            old[path] = target.read_bytes() if before is not None else None
            if after is None:
                staged[path] = None
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.aconsole-fix")
            _ = temporary.write_bytes(base64.b64decode(after))
            if target.exists():
                temporary.chmod(stat.S_IMODE(target.stat().st_mode))
            staged[path] = temporary
    except OSError as error:
        _discard(staged)
        return Applied("failed", f"Could not prepare the change: {error}")
    written: list[str] = []
    try:
        for path, temporary in staged.items():
            if temporary is None:
                (root / path).unlink(missing_ok=True)
            else:
                os.replace(temporary, root / path)
            written.append(path)
    except OSError as error:
        _discard(staged)
        if _restore(root, written, old):
            return Applied("failed", f"Could not write the change, put back: {error}")
        return Applied("partial", f"Written only in part: {error}", tuple(written))
    return Applied("applied", "", tuple(written))


def _discard(staged: dict[str, Path | None]) -> None:
    for temporary in staged.values():
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _restore(root: Path, written: list[str], old: dict[str, bytes | None]) -> bool:
    try:
        for path in written:
            before = old[path]
            if before is None:
                (root / path).unlink(missing_ok=True)
            else:
                _ = (root / path).write_bytes(before)
    except OSError:
        return False
    return True


def _digest(project: ProjectRoot, path: str) -> str | None:
    try:
        with open(project.open(path), "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return None
