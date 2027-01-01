"""Persistent, provider-independent conversation projection for the unified interface."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import Iterable
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time_ns
from typing import final
from uuid import uuid4

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue


def obj(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def text(value: JsonValue) -> str:
    return value if isinstance(value, str) else ""


def items(value: JsonValue) -> list[JsonValue]:
    return value if isinstance(value, list) else []


def detail(value: JsonValue) -> str:
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))[:16000]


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


@final
class DialogState:
    def __init__(self, path: Path, *, notify: bool = True) -> None:
        self.path = path
        previous = read_dialog(path)
        self.provider_id = text(previous.get("provider_id"))
        self.agent_kind = text(previous.get("agent_kind"))
        self.model = text(previous.get("model"))
        self.mode = text(previous.get("mode"))
        self.modes: list[str] = []
        self.effort = text(previous.get("effort"))
        self.efforts: dict[str, list[str]] = {}
        self.entries = {
            text(row.get("id")): row
            for value in items(previous.get("entries"))
            if (row := obj(value)) and text(row.get("id"))
        }
        for entry in self.entries.values():
            if entry.get("status") == "running":
                entry["status"] = "interrupted"
        self.pending: dict[str, JsonValue] = {}
        self.busy = False
        self.started_at_ms: int | None = None
        self.last_output_at_ms: int | None = None
        self.ready = False
        self.error = ""
        self.context: float | None = None
        # "thinking" while the model reasons and shows nothing yet; empty otherwise.
        self.activity = ""
        self.notify = notify
        self._deferred: asyncio.TimerHandle | None = None
        self.truncated = previous.get("truncated") is True
        self.save()

    def put(
        self,
        ident: str,
        kind: str,
        content: str,
        *,
        name: str = "",
        status: str = "completed",
        output: str = "",
        append: bool = False,
    ) -> None:
        old = self.entries.get(ident, {})
        if append:
            content = text(old.get("text")) + content
        entry: dict[str, JsonValue] = {
            "id": ident,
            "kind": kind,
            "text": content[-64000:],
            "name": name,
            "status": status,
            "output": output[-16000:],
        }
        if entry != old:
            if self.busy and kind != "user":
                self.last_output_at_ms = time_ns() // 1_000_000
                self.activity = ""
            self.entries[ident] = entry
            # Streamed text and command output change many times a second: one write per
            # quarter second, and at once when the entry settles.
            if append or (status == "running" and old.get("status") == "running"):
                self._defer()
            else:
                self.save()

    def prompt(self, ident: str, content: str) -> bool:
        if self.busy or ident in self.entries:
            return False
        self.busy = True
        self.started_at_ms = time_ns() // 1_000_000
        self.last_output_at_ms = None
        self.error = ""
        self.activity = ""
        self.put(ident, "user", content)
        return True

    def thinking(self) -> None:
        """The model reasons: a sign of life without an entry to show."""
        if not self.busy:
            return
        self.last_output_at_ms = time_ns() // 1_000_000
        if self.activity != "thinking":
            self.activity = "thinking"
            self.save()
        else:
            self._defer()

    def finish(self, error: str = "") -> None:
        self.busy = False
        self.activity = ""
        self.error = error
        self.pending.clear()
        for entry in self.entries.values():
            if entry.get("status") == "running":
                entry["status"] = "interrupted" if error else "completed"
        self.save()

    def _defer(self) -> None:
        if self._deferred is None:
            self._deferred = asyncio.get_running_loop().call_later(0.25, self.save)

    def save(self) -> None:
        if self._deferred is not None:
            self._deferred.cancel()
            self._deferred = None
        while len(self.entries) > 500:
            self.truncated = True
            del self.entries[next(iter(self.entries))]
        value = {
            "provider_id": self.provider_id,
            "agent_kind": self.agent_kind,
            "model": self.model,
            "mode": self.mode,
            "modes": self.modes,
            "effort": self.effort,
            "efforts": self.efforts,
            "entries": list(self.entries.values()),
            "busy": self.busy,
            "started_at_ms": self.started_at_ms if self.busy else None,
            "last_output_at_ms": self.last_output_at_ms if self.busy else None,
            "ready": self.ready,
            "error": self.error,
            "pending": self.pending,
            "context": self.context,
            "truncated": self.truncated,
            "activity": self.activity if self.busy else "",
        }
        raw = msgspec.json.encode(value)
        while len(raw) > 2 * 1024 * 1024 and len(self.entries) > 1:
            del self.entries[next(iter(self.entries))]
            self.truncated = True
            value["truncated"] = True
            value["entries"] = list(self.entries.values())
            raw = msgspec.json.encode(value)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                _ = stream.write(raw)
                stream.flush()
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
        # PTY output is a notification only. The daemon reads the atomic projection.
        if self.notify:
            print("update", flush=True)


def new_id() -> str:
    return uuid4().hex
