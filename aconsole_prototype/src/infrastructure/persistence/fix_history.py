"""The history of finding fixes of one project, kept beside its state database.

Every change of an item appends its whole new version to ``history.jsonl``; the
last version of an id wins. A diff and the model's answer live in their own
files, so the list stays small even after thousands of fixes.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import final

import msgspec

from contracts.finding_fix_dto import FixItem, TrendPoint
from contracts.fix_batch_dto import FixBatch

_DECODER = msgspec.json.Decoder(FixItem)
_BATCH = msgspec.json.Decoder(FixBatch)
_POINT = msgspec.json.Decoder(TrendPoint)
_POINTS = 500
_COMPACT_AT = 4 * 1024 * 1024


@final
class FixHistory:
    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._log = folder / "history.jsonl"
        self._trend = folder / "trend.jsonl"
        self._batches = folder / "batches.jsonl"
        self.batches: dict[str, FixBatch] = {}
        """By id, oldest first; a record of an earlier version has no batch."""
        self.items: dict[str, FixItem] = {}
        """By id, in the order the fixes were asked for."""
        self.trend: list[TrendPoint] = []
        """Errors and warnings of the project over the fixes, oldest first."""
        self._load()

    def save(self, item: FixItem) -> None:
        self.items[item.fix_id] = item
        self._folder.mkdir(parents=True, exist_ok=True)
        with self._log.open("ab") as stream:
            _ = stream.write(msgspec.json.encode(item) + b"\n")
        if self._log.stat().st_size > _COMPACT_AT:
            self._compact()

    def save_batch(self, batch: FixBatch) -> None:
        self.batches[batch.batch_id] = batch
        self._folder.mkdir(parents=True, exist_ok=True)
        with self._batches.open("ab") as stream:
            _ = stream.write(msgspec.json.encode(batch) + b"\n")

    def measure(self, point: TrendPoint) -> None:
        """Keep a new measurement; an unchanged one only when an hour has passed."""
        last = self.trend[-1] if self.trend else None
        if last is not None and (last.errors, last.warnings) == (point.errors, point.warnings) \
                and point.at_ms - last.at_ms < 3_600_000:
            return
        self.trend = [*self.trend[-(_POINTS - 1):], point]
        self._folder.mkdir(parents=True, exist_ok=True)
        with self._trend.open("ab") as stream:
            _ = stream.write(msgspec.json.encode(point) + b"\n")

    def keep_text(self, fix_id: str, kind: str, text: str) -> None:
        """``kind``: ``diff`` or ``answer``."""
        self._folder.mkdir(parents=True, exist_ok=True)
        _ = (self._folder / f"{fix_id}.{kind}").write_text(text, "utf-8")

    def text(self, fix_id: str, kind: str) -> str:
        try:
            return (self._folder / f"{fix_id}.{kind}").read_text("utf-8")
        except OSError:
            return ""

    def _load(self) -> None:
        try:
            for line in self._batches.read_bytes().splitlines():
                batch = _BATCH.decode(line)
                self.batches[batch.batch_id] = batch
        except (OSError, msgspec.DecodeError):
            pass
        try:
            for line in self._trend.read_bytes().splitlines()[-_POINTS:]:
                self.trend.append(_POINT.decode(line))
        except (OSError, msgspec.DecodeError):
            pass
        try:
            lines = self._log.read_bytes().splitlines()
        except OSError:
            return
        for line in lines:
            try:
                item = _DECODER.decode(line)
            except msgspec.DecodeError:
                continue  # A line cut off by a crash.
            self.items[item.fix_id] = item

    def _compact(self) -> None:
        temporary = self._log.with_suffix(".tmp")
        _ = temporary.write_bytes(b"".join(
            msgspec.json.encode(item) + b"\n" for item in self.items.values()))
        os.replace(temporary, self._log)
