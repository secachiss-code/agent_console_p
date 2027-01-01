"""The history of finding fixes of one project, kept beside its state database.

Every change of an item appends its whole new version to ``history.jsonl``; the
last version of an id wins. A diff and the model's answer live in their own
files; only the newest finished fixes are kept.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterable
from pathlib import Path
from typing import final

import msgspec

from contracts.finding_fix_dto import FixItem, TrendPoint
from contracts.fix_batch_dto import FixBatch

_DECODER = msgspec.json.Decoder(FixItem)
_BATCH = msgspec.json.Decoder(FixBatch)
_POINT = msgspec.json.Decoder(TrendPoint)
_POINTS = 500
_KEPT = 200
_FINISHED = frozenset(("applied", "discarded", "failed", "cancelled", "conflict",
                       "no_cli", "skipped"))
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
        self.batches = {batch.batch_id: batch for batch in _decoded(self._batches, _BATCH)}
        self.trend = _decoded(self._trend, _POINT)[-_POINTS:]
        for item in _decoded(self._log, _DECODER):
            self.items[item.fix_id] = item
        self._forget_old()

    def _forget_old(self) -> None:
        """Keep the newest ``_KEPT`` finished fixes and every one that still waits."""
        done = [item for item in self.items.values() if item.state in _FINISHED]
        for item in done[:-_KEPT]:
            del self.items[item.fix_id]
            for path in (*self._folder.glob(f"{item.fix_id}.*"),
                         *(self._folder / "events").glob(f"{item.fix_id}_*.jsonl")):
                path.unlink(missing_ok=True)
        if len(done) <= _KEPT:
            return
        self._compact()
        used = {item.batch_id for item in self.items.values()}
        self.batches = {key: batch for key, batch in self.batches.items() if key in used}
        _write(self._batches, self.batches.values())
        _write(self._trend, self.trend)

    def _compact(self) -> None:
        _write(self._log, self.items.values())


def _decoded[T](path: Path, decoder: msgspec.json.Decoder[T]) -> list[T]:
    """Every whole line; one cut off by a crash does not hide those after it."""
    found: list[T] = []
    with contextlib.suppress(OSError):
        for line in path.read_bytes().splitlines():
            with contextlib.suppress(msgspec.DecodeError):
                found.append(decoder.decode(line))
    return found


def _write(path: Path, values: Iterable[msgspec.Struct]) -> None:
    temporary = path.with_suffix(".tmp")
    _ = temporary.write_bytes(b"".join(msgspec.json.encode(value) + b"\n" for value in values))
    os.replace(temporary, path)
