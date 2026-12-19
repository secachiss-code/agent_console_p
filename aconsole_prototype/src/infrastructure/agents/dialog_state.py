"""Persistent, provider-independent conversation projection for the unified interface."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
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


@final
class DialogState:
    def __init__(self, path: Path, *, notify: bool = True) -> None:
        self.path = path
        previous = read_dialog(path)
        self.provider_id = text(previous.get("provider_id"))
        self.agent_kind = text(previous.get("agent_kind"))
        self.model = text(previous.get("model"))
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
        self.ready = False
        self.error = ""
        self.context: float | None = None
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
            self.entries[ident] = entry
            if append:
                self._defer()
            else:
                self.save()

    def prompt(self, ident: str, content: str) -> bool:
        if self.busy or ident in self.entries:
            return False
        self.busy = True
        self.error = ""
        self.put(ident, "user", content)
        return True

    def finish(self, error: str = "") -> None:
        self.busy = False
        self.error = error
        self.pending.clear()
        for entry in self.entries.values():
            if entry.get("status") == "running":
                entry["status"] = "interrupted" if error else "completed"
        self.save()

    def _defer(self) -> None:
        if self._deferred is None:
            self._deferred = asyncio.get_running_loop().call_later(0.05, self.save)

    def save(self) -> None:
        if self._deferred is not None:
            self._deferred.cancel()
            self._deferred = None
        # Keep the visible history bounded independently of the provider's full transcript.
        while len(self.entries) > 500:
            self.truncated = True
            del self.entries[next(iter(self.entries))]
        value = {
            "provider_id": self.provider_id,
            "agent_kind": self.agent_kind,
            "model": self.model,
            "entries": list(self.entries.values()),
            "busy": self.busy,
            "ready": self.ready,
            "error": self.error,
            "pending": self.pending,
            "context": self.context,
            "truncated": self.truncated,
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
            _ = stream.write(raw)
        try:
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        # PTY output is a notification only. The daemon reads the atomic projection.
        if self.notify:
            print("update", flush=True)


def new_id() -> str:
    return uuid4().hex


def context_percent(used: JsonValue, limit: JsonValue) -> float | None:
    if isinstance(used, (int, float)) and isinstance(limit, (int, float)) and limit > 0:
        return max(0.0, min(100.0, 100 * used / limit))
    return None


def claude_context(usage: dict[str, JsonValue], limit: JsonValue) -> float | None:
    used = sum(
        value
        for name in (
            "input_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
            "output_tokens",
        )
        if isinstance(value := usage.get(name), (int, float))
    )
    return context_percent(used, limit) if usage else None
