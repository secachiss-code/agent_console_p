"""Changes of one fix, saved with the hash of every file they were made on."""

from __future__ import annotations

import base64
import hashlib
import os
import stat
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


def apply_patch(root: Path, raw: bytes) -> str:
    """Write the changes into ``root``; the answer is empty, or why nothing was written."""
    changes = _DECODER.decode(raw)
    project = ProjectRoot(root)
    for path, (before, _) in changes.items():
        if _digest(project, path) != before:
            return f"{path} changed in the project since the fix was made"
    for path, (_, after) in changes.items():
        target = root / path
        if after is None:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.aconsole-fix")
        _ = temporary.write_bytes(base64.b64decode(after))
        if target.exists():
            temporary.chmod(stat.S_IMODE(target.stat().st_mode))
        os.replace(temporary, target)
    return ""


def _digest(project: ProjectRoot, path: str) -> str | None:
    try:
        with open(project.open(path), "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return None
