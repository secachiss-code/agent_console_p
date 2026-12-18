"""What one attempt of a fix did, line by line: stages, agent actions and CLI output.

Each attempt has its own ``events/<attempt>.jsonl``; a line is appended as it
comes, so a page reconnecting after a while reads on from its last number. An
attempt keeps at most ``_CAP`` bytes; later lines are counted, not kept.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import final

import msgspec

from contracts.fix_batch_dto import FixEvent

_DECODER = msgspec.json.Decoder(FixEvent)
_CAP = 4 * 1024 * 1024
_TEXT = 4000
_SECRET = re.compile(
    r"(?i)(sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{20,}|xox[abp]-[a-z0-9-]{10,}"
    r"|(?:api[_-]?key|token|secret|password|authorization)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?"
    r"[^\s\"',]{6,}|bearer\s+[a-z0-9._-]{12,})")
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def redact(text: str) -> str:
    """Hide what looks like a key or a token before a line is kept or shown."""
    return _SECRET.sub("•••", text)


@final
class FixEventLog:
    def __init__(self, folder: Path) -> None:
        self._folder = folder / "events"
        self._next: dict[str, int] = {}
        self._size: dict[str, int] = {}
        self.cut: set[str] = set()

    def add(self, attempt: str, kind: str, text: str, stage: str = "") -> int:
        """Keep one event; the answer is the number of events of the attempt so far."""
        if not _SAFE_ID.fullmatch(attempt):
            return 0
        seq = self._seq(attempt) + 1
        self._next[attempt] = seq
        if attempt in self.cut:
            return seq
        event = FixEvent(seq=seq, at_ms=time.time_ns() // 1_000_000, kind=kind,
                         text=redact(text[:_TEXT]), stage=stage)
        raw = msgspec.json.encode(event) + b"\n"
        size = self._size.get(attempt, 0) + len(raw)
        if size > _CAP:
            self.cut.add(attempt)
            cut = "Журнал достиг предела; дальнейший вывод не сохранён"
            raw = msgspec.json.encode(msgspec.structs.replace(event, kind="note", text=cut)) + b"\n"
        self._size[attempt] = size
        self._folder.mkdir(parents=True, exist_ok=True)
        with (self._folder / f"{attempt}.jsonl").open("ab") as stream:
            _ = stream.write(raw)
        return seq

    def read(self, attempt: str, after: int, limit: int) -> tuple[list[FixEvent], bool]:
        """Events numbered above ``after``, at most ``limit``, and whether more follow."""
        if not _SAFE_ID.fullmatch(attempt):
            return [], False
        found: list[FixEvent] = []
        try:
            lines = (self._folder / f"{attempt}.jsonl").read_bytes().splitlines()
        except OSError:
            return [], False
        for line in lines:
            try:
                event = _DECODER.decode(line)
            except msgspec.DecodeError:
                continue
            if event.seq > after:
                if len(found) == limit:
                    return found, True
                found.append(event)
        return found, False

    def _seq(self, attempt: str) -> int:
        if attempt not in self._next:
            path = self._folder / f"{attempt}.jsonl"
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            self._size[attempt] = len(data)
            if len(data) > _CAP:
                self.cut.add(attempt)
            last = data.rstrip().rpartition(b"\n")[2]
            try:
                self._next[attempt] = _DECODER.decode(last).seq if last else 0
            except msgspec.DecodeError:
                self._next[attempt] = data.count(b"\n")
        return self._next[attempt]
