"""The saved projection of a conversation: its path, reading and removal."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_values import obj


def dialog_path(settings: Path, project: str, session: str, profile: str) -> Path:
    key = hashlib.sha256(msgspec.json.encode((project, session, profile))).hexdigest()
    return settings.parent / "dialogs" / (key + ".json")


def read_dialog(path: Path | None) -> dict[str, JsonValue]:
    if path is None:
        return {}
    try:
        return obj(JsonSerializer.loads(path.read_text()))
    except OSError, AconsoleError, UnicodeError:
        return {}


_SNAPSHOTS: dict[Path, tuple[tuple[int, int, int], dict[str, JsonValue]]] = {}


def read_dialog_cached(path: Path) -> dict[str, JsonValue]:
    """The projection for frequent status polls: parse the file again only after it changed."""
    try:
        info = path.stat()
    except OSError:
        _ = _SNAPSHOTS.pop(path, None)
        return {}
    key = (info.st_ino, info.st_mtime_ns, info.st_size)
    known = _SNAPSHOTS.get(path)
    if known is None or known[0] != key:
        known = (key, read_dialog(path))
        _SNAPSHOTS[path] = known
    # Callers overwrite top-level keys of a stopped agent; the cached value stays intact.
    return dict(known[1])


def forget_dialogs(
    settings: Path, project: str, session: str, profiles: Iterable[str],
) -> None:
    """Remove what the agents of a deleted session said, whatever profile they used."""
    for profile in profiles:
        path = dialog_path(settings, project, session, profile)
        _ = _SNAPSHOTS.pop(path, None)
        path.unlink(missing_ok=True)
