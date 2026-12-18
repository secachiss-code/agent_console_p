"""The fixes running at once: a task per fix, a stable copy slot per batch.

A batch says how many of its fixes may run together. Each running fix holds a
slot of its batch, and a slot is a copy folder that stays the same from fix to
fix, so the CLI sees the same working directory and the prompt cache keeps its
prefix. Two fixes of one file never run together: the later one would only
meet a changed file when it applies.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import final

from contracts.finding_fix_dto import FixItem
from contracts.fix_batch_dto import FixBatch

MAX_PARALLEL = 8


@final
class FixSlots:
    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task[FixItem]] = {}
        self._held: dict[str, tuple[str, int, str]] = {}
        """fix id → batch id, slot, file."""

    def __len__(self) -> int:
        return len(self.tasks)

    def pick(self, queued: Iterable[FixItem],
             batches: dict[str, FixBatch]) -> list[tuple[FixItem, int]]:
        """The queued fixes that may start now, each with its free slot."""
        chosen: list[tuple[FixItem, int]] = []
        files = {path for _, _, path in self._held.values()}
        for item in queued:
            batch = batches.get(item.batch_id)
            limit = max(1, min(MAX_PARALLEL, batch.parallel if batch else 1))
            used = {slot for owner, slot, _ in self._held.values() if owner == item.batch_id}
            used |= {slot for picked, slot in chosen if picked.batch_id == item.batch_id}
            if len(used) >= limit or item.target.path in files:
                continue
            if len(self._held) + len(chosen) >= MAX_PARALLEL:
                break
            slot = next(index for index in range(limit) if index not in used)
            chosen.append((item, slot))
            files.add(item.target.path)
        return chosen

    def hold(self, item: FixItem, slot: int, task: asyncio.Task[FixItem]) -> None:
        self.tasks[item.fix_id] = task
        self._held[item.fix_id] = (item.batch_id, slot, item.target.path)

    def free(self, fix_id: str) -> None:
        _ = self.tasks.pop(fix_id, None)
        _ = self._held.pop(fix_id, None)

    def of_batch(self, batch_id: str) -> list[asyncio.Task[FixItem]]:
        return [self.tasks[fix_id] for fix_id, (owner, _, _) in self._held.items()
                if batch_id in ("", owner) and fix_id in self.tasks]
